import json
import time
from pathlib import Path

from pipeline.handoff import SCHEMA_PATH, HandoffPayload, handoff_json_schema
from pipeline.hyperparams import AmountParams, DateParams, PipelineConfig, RunSettings
from pipeline.llm import RateLimiter
from pipeline.runner import run_pipeline
from pipeline.samples import make_bulk
from tests.conftest import FakeLLM

N = 50
DELAY = 0.02  # simulated LLM latency per call


def cfg(max_concurrency):
    return PipelineConfig(
        dates=DateParams(method="llm"),
        amounts=AmountParams(method="llm"),
        run=RunSettings(max_concurrency=max_concurrency, requests_per_second=0),
    )


def timed_run(tmp: Path, data: Path, max_concurrency: int):
    llm = FakeLLM(delay=DELAY)
    t0 = time.perf_counter()
    rec = run_pipeline(
        cfg(max_concurrency), data_dir=data, run_root=tmp / ".run", cache_root=tmp / f".cache_{max_concurrency}", llm=llm
    )
    return time.perf_counter() - t0, rec


def test_parallel_is_faster_and_broken_pdf_fails_alone(tmp_path):
    data = tmp_path / ".data"
    make_bulk(data, N)
    broken = data / "broken_co" / "corrupt.pdf"
    broken.parent.mkdir(parents=True)
    broken.write_bytes(b"%PDF-1.7\nnot really a pdf")

    serial_s, serial = timed_run(tmp_path, data, 1)
    parallel_s, parallel = timed_run(tmp_path, data, 16)

    assert parallel_s < serial_s / 2, (serial_s, parallel_s)

    for rec in (serial, parallel):
        s = rec["summary"]
        assert s["pdfs"] == N + 1
        assert s["ok"] == N and s["failed"] == 1
        assert [f["pdf_path"] for f in s["failures"]] == [str(broken)]


def test_handoff_files_validate_against_schema(tmp_path):
    data = tmp_path / ".data"
    make_bulk(data, 5)
    received = []
    rec = run_pipeline(
        cfg(4), data_dir=data, run_root=tmp_path / ".run", cache_root=tmp_path / ".cache",
        llm=FakeLLM(), downstream=received.append,
    )
    files = list(Path(rec["run_dir"]).glob("*/*/handoff.json"))
    assert len(files) == 5 == len(received)
    for f in files:
        payload = HandoffPayload.model_validate_json(f.read_text())
        assert payload.status == "ok" and payload.warnings == []
    # The checked-in JSON Schema is in sync with the model.
    assert json.loads(SCHEMA_PATH.read_text()) == handoff_json_schema()


def test_downstream_failure_stays_local(tmp_path):
    data = tmp_path / ".data"
    make_bulk(data, 3)

    def flaky(payload):
        if payload["pdf_path"].endswith("invoice_0001.pdf"):
            raise RuntimeError("agent unavailable")

    rec = run_pipeline(
        cfg(4), data_dir=data, run_root=tmp_path / ".run", cache_root=tmp_path / ".cache",
        llm=FakeLLM(), downstream=flaky,
    )
    assert rec["summary"]["ok"] == 2 and rec["summary"]["failed"] == 1


def test_rate_limiter_spaces_calls():
    limiter = RateLimiter(50)  # 20 ms apart
    t0 = time.perf_counter()
    for _ in range(6):
        limiter.acquire()
    assert time.perf_counter() - t0 >= 0.09
