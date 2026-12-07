"""Parallel branches, failure isolation and the handoff (LLM: mocked Gemini SDK)."""

import time
from dataclasses import replace
from pathlib import Path

from dummy_data.basic import make_bulk
from hyperparams import RunSettings
from pipeline.handoff import HandoffPayload
from pipeline.llm import RateLimiter
from tests.conftest import get_config, run_pipeline


def cfg(max_concurrency):
    return replace(get_config(), run=RunSettings(max_concurrency=max_concurrency, llm_requests_per_minute={},
                                                 llm_default_requests_per_minute=0))


def timed_run(tmp: Path, data: Path, max_concurrency: int):
    t0 = time.perf_counter()
    rec = run_pipeline(cfg(max_concurrency), data_dir=data, run_root=tmp / ".run",
                       cache_root=tmp / f".cache_{max_concurrency}")
    return time.perf_counter() - t0, rec


def test_parallel_is_faster_and_broken_pdf_fails_alone(tmp_path, mock_gemini):
    n_pdfs = 50
    data = tmp_path / ".data"
    make_bulk(data, n_pdfs)
    mock_gemini.add(data)
    mock_gemini.delay = 0.02  # 20 ms simulated API latency per call
    broken = data / "broken_co" / "corrupt.pdf"
    broken.parent.mkdir(parents=True)
    broken.write_bytes(b"%PDF-1.7\nnot really a pdf")

    serial_s, serial = timed_run(tmp_path, data, 1)
    parallel_s, parallel = timed_run(tmp_path, data, 16)

    assert parallel_s < serial_s / 2, (serial_s, parallel_s)
    for rec in (serial, parallel):
        s = rec["summary"]
        assert s["pdfs"] == n_pdfs + 1
        assert s["ok"] == n_pdfs and s["failed"] == 1
        assert [f["pdf_path"] for f in s["failures"]] == [str(broken)]


def test_handoff_files_validate_against_the_model(tmp_path, mock_gemini):
    data = tmp_path / ".data"
    make_bulk(data, 5)
    mock_gemini.add(data)
    received = []
    rec = run_pipeline(cfg(4), data_dir=data, run_root=tmp_path / ".run", cache_root=tmp_path / ".cache",
                       downstream=received.append)
    files = list(Path(rec["run_dir"]).glob("*/*/handoff.json"))
    assert len(files) == 5 == len(received)
    for f in files:
        payload = HandoffPayload.model_validate_json(f.read_text())
        assert payload.status == "ok" and payload.warnings == []


def test_downstream_failure_stays_local(tmp_path, mock_gemini):
    data = tmp_path / ".data"
    make_bulk(data, 3)
    mock_gemini.add(data)

    def flaky(payload):
        if payload["pdf_path"].endswith("invoice_0001.pdf"):
            raise RuntimeError("agent unavailable")

    rec = run_pipeline(cfg(4), data_dir=data, run_root=tmp_path / ".run", cache_root=tmp_path / ".cache",
                       downstream=flaky)
    assert rec["summary"]["ok"] == 2 and rec["summary"]["failed"] == 1


def test_rate_limiter_spaces_calls():
    limiter = RateLimiter(3000)  # 50 per second: 20 ms apart
    t0 = time.perf_counter()
    for _ in range(6):
        limiter.acquire()
    assert time.perf_counter() - t0 >= 0.09
