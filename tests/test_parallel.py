import json
import time
from dataclasses import replace
from pathlib import Path

from tests.conftest import run_pipeline
from pipeline.handoff import HandoffPayload, handoff_json_schema
from pipeline.llm import RateLimiter
from hyperparams import RunSettings
from pipeline.samples import make_bulk
from tests.conftest import FakeLLM, get_config


def cfg(max_concurrency):
    return replace(get_config("llm"), run=RunSettings(max_concurrency=max_concurrency, llm_requests_per_minute={}, llm_default_requests_per_minute=0))


def timed_run(tmp: Path, data: Path, max_concurrency: int, llm_delay: float):
    llm = FakeLLM(delay=llm_delay)
    t0 = time.perf_counter()
    rec = run_pipeline(
        cfg(max_concurrency), data_dir=data, run_root=tmp / ".run", cache_root=tmp / f".cache_{max_concurrency}", llm=llm
    )
    return time.perf_counter() - t0, rec


def test_parallel_is_faster_and_broken_pdf_fails_alone(tmp_path):
    n_pdfs, llm_delay = 50, 0.02  # 20 ms simulated LLM latency per call
    data = tmp_path / ".data"
    make_bulk(data, n_pdfs)
    broken = data / "broken_co" / "corrupt.pdf"
    broken.parent.mkdir(parents=True)
    broken.write_bytes(b"%PDF-1.7\nnot really a pdf")

    serial_s, serial = timed_run(tmp_path, data, 1, llm_delay)
    parallel_s, parallel = timed_run(tmp_path, data, 16, llm_delay)

    assert parallel_s < serial_s / 2, (serial_s, parallel_s)

    for rec in (serial, parallel):
        s = rec["summary"]
        assert s["pdfs"] == n_pdfs + 1
        assert s["ok"] == n_pdfs and s["failed"] == 1
        assert [f["pdf_path"] for f in s["failures"]] == [str(broken)]


def test_handoff_files_validate_against_schema(tmp_path, repo_root):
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
    schema_file = repo_root / "schemas" / "handoff.schema.json"
    assert json.loads(schema_file.read_text()) == handoff_json_schema()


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
    limiter = RateLimiter(3000)  # 50 per second: 20 ms apart
    t0 = time.perf_counter()
    for _ in range(6):
        limiter.acquire()
    assert time.perf_counter() - t0 >= 0.09
