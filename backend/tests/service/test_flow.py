"""The run's flow (service/flow.py, GET /api/runs/<id>/flow): what Horizon's "Show the flow" shows."""

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from service.api import create_service
from service.settings import RunServiceSettings

SOURCE = {"mail_id": "m1", "from": "Anna <anna@x.test>", "subject": "Hello", "received_at": "2026-12-09T08:00:00+00:00"}
STEPS = {
    "parse": {"status": "ok", "started_at": "2026-12-09T08:00:05.000+00:00", "cache": "miss", "seconds": 0.4},
    "extract": {"status": "ok", "started_at": "2026-12-09T08:00:05.400+00:00", "cache": "miss", "seconds": 2.5,
                "input_tokens": 1200, "output_tokens": 150},
    "again": {"status": "ok", "started_at": "2026-12-09T08:00:07.900+00:00", "cache": "hit", "seconds": 0.01},
    "broken": {"status": "error", "started_at": "2026-12-09T08:00:08.000+00:00", "cache": "miss", "seconds": 1.0,
               "error": "LLMError: rate limited {'detail': 'x'}"},
    "check": {"status": "skipped", "started_at": "2026-12-09T08:00:09.000+00:00", "error": "upstream 'broken' did not succeed"},
}
SETTINGS = {"parse": {"engine": "pymupdf"}, "extract": {"provider": "groq", "model": "openai/gpt-oss-20b"},
            "again": {"provider": "gemini", "model": "gemini-3.5-flash-lite"},
            "broken": {"provider": "anthropic", "model": "claude-x"}}


def test_the_flow_shows_each_step_and_which_llm_was_called(tmp_path):
    api = create_service(RunServiceSettings(database_url=f"sqlite:///{tmp_path}/runs.db"), start_worker=False)
    store = api.state.store
    run = store.add("invoice.pdf", b"%PDF-1.4 x", SOURCE)
    assert store.start(run.id)
    base = datetime.now(UTC)  # the steps run after the run arrived, in this order
    steps = {name: {**step, "started_at": (base + timedelta(seconds=i + 1)).isoformat()}
             for i, (name, step) in enumerate(STEPS.items())}
    answer = {"status": "partial", "steps": steps, "problems": [], "settings": {"hash": "abc123", "params": SETTINGS}}
    assert store.finish(run.id, answer, {"summary": "Half done. Needs a manual check."}, None)
    store.add_corrections(run.id, 1, [{"field": "total", "read_value": 1, "new_value": 2}], "Anna")
    assert store.store(run.id, "Anna")
    with TestClient(api) as client:
        flow = client.get(f"/api/runs/{run.id}/flow").json()
    assert flow["app"] == "HIRO" and flow["run_id"] == run.id
    events = flow["events"]
    assert [e["kind"] for e in events][:2] == ["mail", "received"]  # the mail is older than the run
    assert len(events[1]["at"]) == len("2026-12-09T08:00:00.000+00:00")  # to the millisecond, for the order
    assert events == sorted(events, key=lambda e: e["at"])
    titles = [e["title"] for e in events]
    assert "parse: PyMuPDF, locally" in titles
    llm = next(e for e in events if e["title"] == "extract: LLM call to groq (openai/gpt-oss-20b)")
    assert llm["kind"] == "llm" and llm["llm"]["input_tokens"] == 1200 and llm["seconds"] == 2.5
    assert llm["detail"] == "1,200 tokens in, 150 tokens out" and llm["at"] == steps["extract"]["started_at"][:23] + "+00:00"
    assert "again: from the cache, no LLM call" in titles
    failed = next(e for e in events if e["title"] == "broken: LLM call to anthropic (claude-x) failed")
    assert failed["detail"].startswith("LLMError: rate limited")
    assert "check: skipped" in titles
    assert any(t.startswith("Read 1 finished") for t in titles)
    assert "total corrected by Anna" in titles
    stored = next(e for e in events if e["kind"] == "stored")
    assert stored["title"] == "Stored by Anna" and stored["at"] >= events[1]["at"]


def test_unknown_run_is_404(tmp_path):
    api = create_service(RunServiceSettings(database_url=f"sqlite:///{tmp_path}/runs.db"), start_worker=False)
    with TestClient(api) as client:
        assert client.get("/api/runs/nope/flow").status_code == 404
