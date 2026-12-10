"""The service (service/, with database/ and integrations/): HIRO inside Horizon. A fake pipeline and a fake Horizon:
no API is called, nothing leaves the test."""

from __future__ import annotations

import json
import os
import secrets
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from integrations.horizon import HttpAnswer
from service.multipart import parse_form
from integrations.pipeline import PipelineClient, PipelineDown, ReadFailed, result_line
from service.api import create_service
from service.settings import RunServiceSettings
from database import RunStore

PDF = b"%PDF-1.4 test invoice"


def answer(status="ok", problems=(), **values):
    vals = dict(invoice_date="2026-11-20", due_date="2026-12-20", currency="DKK", net=1000.0, vat=250.0, total=1250.0)
    vals.update(values)
    return {
        "status": status,
        "invoice": {"company": "", "pdf_path": "x.pdf", "status": status, "values": vals, "warnings": [], "nodes": {}},
        "steps": {"parse": {"status": "ok"}, "dates": {"status": "ok"}, "amounts": {"status": "ok"}},
        "problems": list(problems),
    }


class FakePipeline:
    """Answers each read with the next answer (the last one repeats); records the file names."""

    def __init__(self, *answers):
        self.answers = list(answers) or [answer()]
        self.read_names: list[str] = []

    def __call__(self, pdf, file_name):
        self.read_names.append(file_name)
        a = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(a, Exception):
            raise a
        return a


class FakeHorizon:
    """Records the updates and answers like Horizon, with the card (and its number,
    shortId); set `down` to make it unreachable."""

    def __init__(self):
        self.calls: list[tuple[str, str, dict]] = []
        self.down = False
        self.cards: dict[str, str] = {}  # externalId -> shortId

    def __call__(self, method, url, body, api_key):
        if self.down:
            raise ConnectionError("Horizon is down")
        assert api_key == "hz_hiro"
        self.calls.append((method, url, body))
        external_id = body.get("externalId") or url.rsplit("/", 1)[-1]
        if method == "GET" and external_id not in self.cards:
            return HttpAnswer(404, '{"error": "Task not found"}')
        short = self.cards.setdefault(external_id, f"c{len(self.cards) + 1:03d}")
        return HttpAnswer(201 if method == "POST" else 200, json.dumps({"externalId": external_id, "shortId": short}))

    def updates(self, run_id):
        return [c[2] for c in self.calls if c[1].endswith(f"/api/v1/tasks/{run_id}")]


def settings(tmp_path: Path, **kw) -> RunServiceSettings:
    values = dict(
        database_url=f"sqlite:///{tmp_path}/data/runs.db",
        public_url="http://hiro.test",
        horizon_url="http://horizon.test",
        horizon_api_key="hz_hiro",
        horizon_public_url="http://board.test",
        inbox_token="secret",
        demo_mode=True,
        demo_control_token="demo",
        retry_seconds=(0,),
    )
    return RunServiceSettings(**{**values, **kw})


def multipart(files: list[tuple[str, bytes]], note: dict) -> tuple[bytes, str]:
    """Exactly how Horizon's mail handler builds its POST /inbox body (mailhandler/handler.py)."""
    boundary = f"----horizon{secrets.token_hex(12)}"
    out = b""
    for name, data in files:
        out += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"files\"; filename=\"{name}\"\r\n"
                f"Content-Type: application/pdf\r\n\r\n").encode() + data + b"\r\n"
    out += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"note\"\r\n"
            f"Content-Type: application/json\r\n\r\n").encode() + json.dumps(note).encode() + b"\r\n"
    out += f"--{boundary}--\r\n".encode()
    return out, f"multipart/form-data; boundary={boundary}"


def mail(mail_id="m7"):
    return {"mail_id": mail_id, "from": "Nordlys <billing@nordlys.test>", "subject": "Three invoices",
            "url": f"http://mail.test/mails/{mail_id}"}


def deliver(client, files, note=None, token="secret"):
    body, content_type = multipart(files, note or mail())
    return client.post("/inbox", content=body, headers={"Content-Type": content_type, "Authorization": f"Bearer {token}"})


@pytest.fixture
def hiro(tmp_path):
    horizon, pipeline = FakeHorizon(), FakePipeline()
    api = create_service(settings(tmp_path), read=pipeline, send=horizon, start_worker=False)
    with TestClient(api) as client:
        yield client, api.state, horizon, pipeline


def test_one_mail_with_three_invoices_gives_three_runs_each_with_its_own_card_and_link(hiro):
    client, state, horizon, pipeline = hiro
    for name in ("a.pdf", "b.pdf", "c.pdf"):  # the mail handler hands over one PDF per call
        # three different invoices (the same PDF three times would be a duplicate)
        assert deliver(client, [(name, PDF + name.encode())]).json() == {"ok": True, "placed": [name]}
    state.worker.run_once(wait=True)

    runs = client.get("/api/runs?mail=m7").json()["runs"]
    assert sorted(r["title"] for r in runs) == ["a.pdf", "b.pdf", "c.pdf"]
    assert sorted(pipeline.read_names) == ["a.pdf", "b.pdf", "c.pdf"]
    for r in runs:
        post = next(c[2] for c in horizon.calls if c[0] == "POST" and c[2]["externalId"] == r["id"])
        assert post["status"] == "STAGED" and post["title"] == r["title"] and post["mailTask"] == "mail-m7"
        assert 'Received by mail from Nordlys <billing@nordlys.test>: "Three invoices".' in post["description"]
        running, ready = horizon.updates(r["id"])
        assert running == {"status": "RUNNING"}
        assert ready == {"status": "READY", "result": "DKK 1,250.00, due 2026-12-20. Ready to approve.",
                         "resultUrl": f"http://hiro.test/runs/{r['id']}"}  # one card, one run
    assert len({r["id"] for r in runs}) == 3


def test_a_run_keeps_the_pipelines_whole_answer_and_its_pdf(hiro):
    client, state, *_ = hiro
    deliver(client, [("nordlys 4471.pdf", PDF)])
    state.worker.run_once(wait=True)
    run_id = client.get("/api/runs").json()["runs"][0]["id"]

    r = client.get(f"/api/runs/{run_id}").json()
    assert r["status"] == "READY" and r["status_label"] == "Ready to store" and r["reads"] == 1
    assert r["answer"]["steps"]["parse"]["status"] == "ok" and r["answer"]["invoice"]["values"]["total"] == 1250.0
    assert r["source"]["mail_id"] == "m7" and r["error"] is None
    pdf = client.get(r["pdf_url"])
    assert pdf.content == PDF and pdf.headers["content-type"] == "application/pdf"
    assert client.get("/api/runs/hiro-nope").status_code == 404
    assert client.get("/api/info").json() == {"app": "HIRO", "horizon_url": "http://board.test"}


def test_store_completes_the_card_once(hiro):
    client, state, horizon, _ = hiro
    deliver(client, [("a.pdf", PDF)])
    state.worker.run_once(wait=True)
    run_id = client.get("/api/runs").json()["runs"][0]["id"]

    assert client.post(f"/api/runs/{run_id}/store").json()["status"] == "STORED"
    assert client.post(f"/api/runs/{run_id}/store").json()["status"] == "STORED"  # twice is harmless
    state.horizon.flush()
    assert horizon.updates(run_id)[-1] == {"status": "DONE"}
    assert horizon.updates(run_id).count({"status": "DONE"}) == 1
    assert client.post(f"/api/runs/{run_id}/read-again").status_code == 409  # its card is completed


def test_read_again_reads_the_pdf_with_the_settings_now_and_updates_the_card(tmp_path):
    horizon = FakeHorizon()
    pipeline = FakePipeline(answer("partial", ["amounts: no total found"], total=None), answer())
    api = create_service(settings(tmp_path), read=pipeline, send=horizon, start_worker=False)
    with TestClient(api) as client:
        deliver(client, [("a.pdf", PDF)])
        api.state.worker.run_once(wait=True)
        run_id = client.get("/api/runs").json()["runs"][0]["id"]
        first = client.get(f"/api/runs/{run_id}").json()
        assert first["result"]["summary"] == "Total unknown, due 2026-12-20. amounts: no total found. Needs a manual check."

        assert client.post(f"/api/runs/{run_id}/read-again").json()["status"] == "STAGED"
        api.state.worker.run_once(wait=True)
        again = client.get(f"/api/runs/{run_id}").json()
        assert again["reads"] == 2 and again["result"]["summary"] == "DKK 1,250.00, due 2026-12-20. Ready to approve."
    statuses = [u.get("status") for u in horizon.updates(run_id)]
    assert statuses == ["RUNNING", "READY", "RUNNING", "READY"]  # the card goes back to Running, then Ready


def test_a_failed_read_still_reaches_the_board_and_can_be_stored(tmp_path):
    for read_result, error in [
        (answer("failed", ["parse: LLAMA_CLOUD_API_KEY is not set"]), "parse: LLAMA_CLOUD_API_KEY is not set"),
        (ReadFailed("the pipeline refused the file (HTTP 502)"), "the pipeline refused the file (HTTP 502)"),
    ]:
        horizon = FakeHorizon()
        api = create_service(settings(tmp_path / error[:5]), read=FakePipeline(read_result), send=horizon,
                             start_worker=False)
        with TestClient(api) as client:
            deliver(client, [("a.pdf", PDF)])
            api.state.worker.run_once(wait=True)
            r = client.get("/api/runs").json()["runs"][0]
            assert r["error"] == error and r["status"] == "READY"
            assert horizon.updates(r["id"])[-1]["result"] == f"Could not read the PDF: {error}. Needs a manual check."
            assert client.post(f"/api/runs/{r['id']}/store").json()["status"] == "STORED"


def test_inbox_checks_the_token_and_the_files(hiro):
    client, state, horizon, _ = hiro
    assert deliver(client, [("a.pdf", PDF)], token="wrong").status_code == 401
    assert deliver(client, [("a.pdf", b"hello")]).status_code == 400  # not a PDF
    assert deliver(client, [("a.pdf", PDF)], note={"subject": "no id"}).status_code == 400
    assert deliver(client, []).status_code == 400
    r = client.post("/inbox", content=b"{}", headers={"Content-Type": "application/json", "Authorization": "Bearer secret"})
    assert r.status_code == 400
    assert deliver(client, [("../../etc/x.pdf", PDF)]).json()["placed"] == ["x.pdf"]
    assert client.get("/health").json()["status"] == "ok"


def test_inbox_is_off_without_a_token(tmp_path):
    api = create_service(settings(tmp_path, inbox_token=""), read=FakePipeline(), send=FakeHorizon(), start_worker=False)
    with TestClient(api) as client:
        assert deliver(client, [("a.pdf", PDF)]).status_code == 404


def test_updates_wait_while_horizon_is_down_and_go_out_in_order(hiro):
    client, state, horizon, _ = hiro
    horizon.down = True
    deliver(client, [("a.pdf", PDF)])
    state.worker.run_once(wait=True)
    assert horizon.calls == [] and client.get("/health").json()["outbox_pending"] == 3
    horizon.down = False
    state.horizon.flush()
    assert [c[2].get("status") for c in horizon.calls] == ["STAGED", "RUNNING", "READY"]


def test_without_horizon_nothing_is_reported(tmp_path):
    api = create_service(settings(tmp_path, horizon_url=""), read=FakePipeline(), send=FakeHorizon(), start_worker=False)
    with TestClient(api) as client:
        deliver(client, [("a.pdf", PDF)])
        api.state.worker.run_once(wait=True)
        assert client.get("/api/runs").json()["runs"][0]["status"] == "READY"
        assert client.get("/health").json() == {"status": "ok", "app": "HIRO", "horizon": "not configured",
                                                "outbox_pending": 0, "paused": False}


def test_horizons_demo_controls(hiro, tmp_path):
    client, state, _, pipeline = hiro
    demo = {"x-demo-token": "demo"}
    assert client.get("/demo/status").status_code == 403
    assert client.post("/demo/pause", headers=demo).json()["paused"] is True
    deliver(client, [("a.pdf", PDF)])
    state.worker.run_once(wait=True)
    assert pipeline.read_names == []  # paused: waits
    assert client.post("/demo/resume", headers=demo).json() == {"app": "HIRO", "paused": False, "open": 1}
    state.worker.run_once(wait=True)
    assert pipeline.read_names == ["a.pdf"]
    assert client.post("/demo/reset", headers=demo).json()["open"] == 0
    assert client.get("/api/runs").json() == {"runs": []}
    with state.store.engine.connect() as c:  # the PDFs are gone too
        assert c.execute(text("SELECT COUNT(*) FROM documents")).scalar() == 0

    off = create_service(settings(tmp_path / "off", demo_mode=False), read=FakePipeline(), send=FakeHorizon(),
                         start_worker=False)
    with TestClient(off) as c:
        assert c.get("/demo/status", headers=demo).status_code == 404


def test_a_run_shows_as_reading_only_once_its_read_starts(tmp_path):
    """One read at a time: the others stay waiting (Staging on the board), and a demo
    reset while they wait leaves nothing behind."""
    started, release = threading.Event(), threading.Event()

    def slow(pdf, file_name):
        started.set()
        release.wait(5)
        return answer()

    horizon = FakeHorizon()
    api = create_service(settings(tmp_path, read_workers=1), read=slow, send=horizon, start_worker=False)
    with TestClient(api) as client:
        deliver(client, [("a.pdf", PDF)])
        deliver(client, [("b.pdf", PDF)])
        api.state.worker.run_once()
        assert started.wait(5)
        status = {r["title"]: r["status"] for r in client.get("/api/runs").json()["runs"]}
        assert status == {"a.pdf": "RUNNING", "b.pdf": "STAGED"}  # b waits its turn
        api.state.worker.run_once()  # a second round doesn't queue b twice
        client.post("/demo/reset", headers={"x-demo-token": "demo"})
        release.set()
        api.state.worker._pool.shutdown(wait=True)
        assert client.get("/api/runs").json() == {"runs": []}
    reading = [c for c in horizon.calls if c[2] == {"status": "RUNNING"}]
    assert len(reading) == 1  # only a was ever reported as Running


def test_while_the_pipeline_cannot_be_reached_the_run_waits_and_is_tried_again(hiro):
    client, state, horizon, _ = hiro
    pipeline = FakePipeline(PipelineDown("the pipeline could not be reached"), answer())
    state.worker.read = pipeline
    deliver(client, [("a.pdf", PDF)])
    state.worker.run_once(wait=True)  # the pipeline is still starting
    r = client.get("/api/runs").json()["runs"][0]
    assert r["status"] == "STAGED" and r["error"] is None and r["reads"] == 0
    state.worker.run_once(wait=True)  # next round: it is up
    r = client.get(f"/api/runs/{r['id']}").json()
    assert r["status"] == "READY" and r["error"] is None and r["reads"] == 1
    assert [u.get("status") for u in horizon.updates(r["id"])] == ["RUNNING", "RUNNING", "READY"]


def with_settings(a, settings_hash):
    return {**a, "settings": {"hash": settings_hash, "params": {"dates": {"model": settings_hash}}}}


def test_every_read_is_kept_with_the_settings_that_made_it(tmp_path):
    pipeline = FakePipeline(with_settings(answer("partial", ["amounts: no total found"], total=None), "aaaa"),
                            with_settings(answer(), "bbbb"))
    api = create_service(settings(tmp_path), read=pipeline, send=FakeHorizon(), start_worker=False)
    with TestClient(api) as client:
        deliver(client, [("a.pdf", PDF)])
        api.state.worker.run_once(wait=True)
        run_id = client.get("/api/runs").json()["runs"][0]["id"]
        client.post(f"/api/runs/{run_id}/read-again")
        api.state.worker.run_once(wait=True)

        r = client.get(f"/api/runs/{run_id}").json()
        assert [(h["number"], h["outcome"], h["settings_hash"]) for h in r["history"]] == [(1, "partial", "aaaa"), (2, "ok", "bbbb")]
        assert r["history"][0]["result"]["summary"].startswith("Total unknown")
        assert r["history"][1]["result"]["summary"].startswith("DKK 1,250.00")
        assert r["reads"] == 2 and r["settings_hash"] == "bbbb"
        assert r["answer"]["invoice"]["values"]["total"] == 1250.0 and "settings" not in r["answer"]  # the latest
        with api.state.store.engine.connect() as c:  # the settings are stored with each read
            rows = c.execute(text("SELECT number, settings FROM reads ORDER BY number")).all()
        assert [(n, s if isinstance(s, dict) else json.loads(s)) for n, s in rows] == [
            (1, {"dates": {"model": "aaaa"}}), (2, {"dates": {"model": "bbbb"}})]


def test_the_same_pdf_is_stored_once_and_all_its_runs_are_found(hiro):
    client, state, *_ = hiro
    deliver(client, [("a.pdf", PDF)], note=mail("m1"))
    deliver(client, [("again.pdf", PDF)], note=mail("m2"))  # the same PDF in another mail
    deliver(client, [("other.pdf", b"%PDF-other")], note=mail("m3"))
    state.worker.run_once(wait=True)
    runs = client.get("/api/runs").json()["runs"]
    sha = next(r["pdf_sha256"] for r in runs if r["title"] == "a.pdf")
    same = client.get(f"/api/runs?pdf={sha}").json()["runs"]
    assert sorted(r["title"] for r in same) == ["a.pdf", "again.pdf"]
    with state.store.engine.connect() as c:
        assert c.execute(text("SELECT COUNT(*) FROM documents")).scalar() == 2
    assert client.get(same[0]["pdf_url"]).content == PDF


def test_run_results_has_a_row_per_read_with_the_values_as_columns(hiro):
    client, state, *_ = hiro
    deliver(client, [("a.pdf", PDF)])
    state.worker.run_once(wait=True)
    run_id = client.get("/api/runs").json()["runs"][0]["id"]
    client.post(f"/api/runs/{run_id}/read-again")
    state.worker.run_once(wait=True)
    client.post(f"/api/runs/{run_id}/store")
    with state.store.engine.connect() as c:
        rows = c.execute(text(
            "SELECT run_id, file_name, read_number, invoice_date, due_date, currency, net, vat, total, "
            "outcome, run_status, latest, mail_subject FROM run_results ORDER BY read_number")).all()
    assert [tuple(r) for r in rows] == [
        (run_id, "a.pdf", 1, "2026-11-20", "2026-12-20", "DKK", 1000.0, 250.0, 1250.0, "ok", "STORED", 0, "Three invoices"),
        (run_id, "a.pdf", 2, "2026-11-20", "2026-12-20", "DKK", 1000.0, 250.0, 1250.0, "ok", "STORED", 1, "Three invoices"),
    ]


def test_the_runs_survive_a_restart_of_the_service(tmp_path):
    first = create_service(settings(tmp_path), read=FakePipeline(), send=FakeHorizon(), start_worker=False)
    with TestClient(first) as client:
        deliver(client, [("a.pdf", PDF)])
        first.state.worker.run_once(wait=True)
    again = create_service(settings(tmp_path), read=FakePipeline(), send=FakeHorizon(), start_worker=False)
    with TestClient(again) as client:
        (r,) = client.get("/api/runs").json()["runs"]
        assert r["status"] == "READY" and r["reads"] == 1 and client.get(r["pdf_url"]).content == PDF


@pytest.mark.skipif(not os.environ.get("TEST_DATABASE_URL"), reason="set TEST_DATABASE_URL to a PostgreSQL database")
def test_postgresql(tmp_path):
    """The same flow on PostgreSQL (e.g. TEST_DATABASE_URL=postgresql://hiro:...@localhost:5433/hiro_test).
    Empties the database first: never point it at real data."""
    url = os.environ["TEST_DATABASE_URL"]
    RunStore(url).reset()
    api = create_service(settings(tmp_path, database_url=url), read=FakePipeline(with_settings(answer(), "cccc")),
                         send=FakeHorizon(), start_worker=False)
    with TestClient(api) as client:
        deliver(client, [("a.pdf", PDF)])
        api.state.worker.run_once(wait=True)
        r = client.get("/api/runs").json()["runs"][0]
        client.post(f"/api/runs/{r['id']}/read-again")
        api.state.worker.run_once(wait=True)
        assert client.get(f"/api/runs/{r['id']}").json()["settings_hash"] == "cccc"
        assert client.get(r["pdf_url"]).content == PDF
        with api.state.store.engine.connect() as c:
            row = c.execute(text("SELECT total, currency, latest FROM run_results WHERE read_number = 2")).one()
        assert (float(row.total), row.currency, row.latest) == (1250.0, "DKK", True)
    RunStore(url).reset()


def test_each_run_knows_the_number_of_its_card_in_horizon(hiro):
    client, state, horizon, _ = hiro
    deliver(client, [("a.pdf", PDF)])
    deliver(client, [("b.pdf", PDF)])
    state.worker.run_once(wait=True)
    runs = {r["title"]: r for r in client.get("/api/runs").json()["runs"]}
    assert {t: r["task_short_id"] for t, r in runs.items()} == {
        t: horizon.cards[r["id"]] for t, r in runs.items()}  # the number Horizon shows on the card
    with state.store.engine.connect() as c:
        row = c.execute(text("SELECT task_short_id, file_name FROM run_results WHERE run_id = :id"),
                        {"id": runs["a.pdf"]["id"]}).one()
    assert row == (horizon.cards[runs["a.pdf"]["id"]], "a.pdf")


def test_card_numbers_of_older_runs_are_asked_from_horizon(hiro):
    client, state, horizon, _ = hiro
    deliver(client, [("a.pdf", PDF)])
    deliver(client, [("gone.pdf", PDF)])
    state.worker.run_once(wait=True)
    a, gone = sorted(client.get("/api/runs").json()["runs"], key=lambda r: r["title"])
    with state.store.engine.begin() as c:  # as if made before HIRO stored the numbers
        c.execute(text("UPDATE runs SET task_short_id = NULL"))
    del horizon.cards[gone["id"]]  # this card no longer exists in Horizon
    assert state.horizon.fill_in_card_numbers() == 1
    assert client.get(f"/api/runs/{a['id']}").json()["task_short_id"] == horizon.cards[a["id"]]
    assert client.get(f"/api/runs/{gone['id']}").json()["task_short_id"] is None
    assert horizon.calls[-1][0] == "GET"


def test_an_older_database_gets_the_new_columns_and_keeps_its_data(tmp_path):
    url = f"sqlite:///{tmp_path}/old.db"
    store = RunStore(url)
    store.add("a.pdf", PDF, mail())
    with store.engine.begin() as c:  # the database as an older version of HIRO left it
        c.execute(text("DROP VIEW run_results"))
        c.execute(text("DROP TABLE alembic_version"))  # from before Alembic
        c.execute(text("DROP INDEX ix_runs_task_short_id"))
        c.execute(text("ALTER TABLE runs DROP COLUMN task_short_id"))
    newer = RunStore(url)
    (run,) = newer.latest()
    assert run.title == "a.pdf" and run.task_short_id is None
    newer.set_task_short_id(run.id, "by6f")
    assert newer.get(run.id).task_short_id == "by6f"


def test_the_result_is_json_with_the_summary_values_and_problems(tmp_path):
    pipeline = FakePipeline(answer("partial", ["amounts: no total found"], total=None))
    api = create_service(settings(tmp_path), read=pipeline, send=FakeHorizon(), start_worker=False)
    with TestClient(api) as client:
        deliver(client, [("a.pdf", PDF)])
        api.state.worker.run_once(wait=True)
        r = client.get("/api/runs").json()["runs"][0]
        assert r["result"]["checks"]["status"] == "ok"  # the checks (invoices/checks/): nothing found
        assert {k: v for k, v in r["result"].items() if k != "checks"} == {
            "summary": "Total unknown, due 2026-12-20. amounts: no total found. Needs a manual check.",
            "outcome": "partial",
            "values": {"invoice_date": "2026-11-20", "due_date": "2026-12-20", "currency": "DKK",
                       "net": 1000.0, "vat": 250.0, "total": None},
            "problems": ["amounts: no total found"],
            "error": None,
        }
        assert r["history"][0]["result"] == r["result"]
        with api.state.store.engine.connect() as c:  # queryable in SQL; the view has the summary as text
            assert c.execute(text("SELECT json_extract(result, '$.values.currency') FROM reads")).scalar() == "DKK"
            assert c.execute(text("SELECT summary FROM run_results")).scalar() == r["result"]["summary"]


def test_a_failed_read_has_its_error_in_the_result(tmp_path):
    api = create_service(settings(tmp_path), read=FakePipeline(ReadFailed("the pipeline refused the file (x)")),
                         send=FakeHorizon(), start_worker=False)
    with TestClient(api) as client:
        deliver(client, [("a.pdf", PDF)])
        api.state.worker.run_once(wait=True)
        result = client.get("/api/runs").json()["runs"][0]["result"]
    assert result == {"summary": "Could not read the PDF: the pipeline refused the file (x). Needs a manual check.",
                      "outcome": "failed", "values": {}, "problems": [], "error": "the pipeline refused the file (x)"}


def test_an_older_database_with_text_results_is_converted_once(tmp_path):
    url = f"sqlite:///{tmp_path}/old.db"
    store = RunStore(url)
    run = store.add("a.pdf", PDF, mail())
    with store.engine.begin() as c:  # as an older version left it: the result a line of text, version 0
        c.execute(text("UPDATE runs SET status = 'READY', result = 'DKK 1,250.00. Ready to approve.'"))
        c.execute(text("INSERT INTO reads (run_id, number, started_at, finished_at, result) "
                       "VALUES (:id, 1, '2026-12-01', '2026-12-01', 'DKK 1,250.00. Ready to approve.')"), {"id": run.id})
        c.execute(text("DROP TABLE alembic_version"))  # from before Alembic: schema_version at 0
        c.execute(text("CREATE TABLE schema_version (version INTEGER NOT NULL)"))
        c.execute(text("INSERT INTO schema_version (version) VALUES (0)"))
    newer = RunStore(url)
    assert newer.migrated["legacy"] == [1] and newer.migrated["revisions"] == ["0002"]
    got = newer.get(run.id)
    assert got.result == {"summary": "DKK 1,250.00. Ready to approve."}
    assert got.history[0].result == {"summary": "DKK 1,250.00. Ready to approve."}
    assert RunStore(url).migrated == {"legacy": [], "revisions": []}  # once only
    assert RunStore(f"sqlite:///{tmp_path}/new.db").migrated == {"legacy": [], "revisions": ["0001", "0002"]}  # a new database: every revision


@pytest.mark.skipif(not os.environ.get("TEST_DATABASE_URL"), reason="set TEST_DATABASE_URL to a PostgreSQL database")
def test_postgresql_text_results_become_jsonb():
    url = os.environ["TEST_DATABASE_URL"]
    store = RunStore(url)
    store.reset()
    run = store.add("a.pdf", PDF, mail())
    with store.engine.begin() as c:  # back to how an older version left it
        c.execute(text("DROP VIEW run_results"))
        for table in ("runs", "reads"):
            c.execute(text(f"ALTER TABLE {table} ALTER COLUMN result TYPE text USING result->>'summary'"))
        c.execute(text("UPDATE runs SET result = 'DKK 1,250.00. Ready to approve.'"))
        c.execute(text("DROP TABLE alembic_version"))  # from before Alembic: schema_version at 0
        c.execute(text("CREATE TABLE schema_version (version INTEGER NOT NULL)"))
        c.execute(text("INSERT INTO schema_version (version) VALUES (0)"))
    newer = RunStore(url)
    assert newer.migrated["legacy"] == [1] and newer.migrated["revisions"] == ["0002"]
    with newer.engine.connect() as c:
        kinds = c.execute(text("SELECT table_name, data_type FROM information_schema.columns "
                               "WHERE column_name = 'result' AND table_name IN ('runs', 'reads') ORDER BY 1")).all()
        assert [tuple(k) for k in kinds] == [("reads", "jsonb"), ("runs", "jsonb")]
        assert c.execute(text("SELECT result->>'summary' FROM runs")).scalar() == "DKK 1,250.00. Ready to approve."
    assert newer.get(run.id).result == {"summary": "DKK 1,250.00. Ready to approve."}
    newer.reset()


def test_result_line():
    assert result_line(answer()) == ("DKK 1,250.00, due 2026-12-20. Ready to approve.", None)
    assert result_line(answer("partial"))[0] == "DKK 1,250.00, due 2026-12-20. Some values could not be read. Needs a manual check."
    assert result_line(answer(currency=None, due_date=None))[0] == "1,250.00. Ready to approve."
    line, error = result_line(answer("failed", ["parse: not a PDF"]))
    assert line == "Could not read the PDF: parse: not a PDF. Needs a manual check." and error == "parse: not a PDF"


def test_settings_come_from_environment_variables():
    s = RunServiceSettings.from_env({"PORT": "8001", "DEMO_MODE": "true", "PIPELINE_TIMEOUT": "30",
                                     "DATABASE_URL": "postgresql://hiro:pw@db:5432/hiro", "RETRY_SECONDS": "1,2", "HORIZON_URL": ""})
    assert (s.port, s.demo_mode, s.pipeline_timeout, s.retry_seconds) == (8001, True, 30.0, (1, 2))
    assert s.database_url == "postgresql://hiro:pw@db:5432/hiro"
    assert s.horizon_url == "" and not s.horizon_configured
    assert RunServiceSettings(public_url="http://x/").run_url("hiro-1") == "http://x/runs/hiro-1"


def test_parse_form_reads_the_mail_handlers_body():
    body, content_type = multipart([("a.pdf", PDF), ("b.pdf", b"%PDF-2")], mail())
    form = parse_form(body, content_type)
    assert form.files == [("a.pdf", PDF), ("b.pdf", b"%PDF-2")]
    assert json.loads(form.fields["note"])["mail_id"] == "m7"
    with pytest.raises(ValueError):
        parse_form(b"{}", "application/json")


def test_pipeline_client_posts_the_pdf_and_explains_failures():
    seen = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            seen["path"], seen["name"] = self.path, self.headers["X-Filename"]
            seen["body"] = self.rfile.read(int(self.headers["Content-Length"]))
            status, body = self.server.reply  # type: ignore[attr-defined]
            self.send_response(status)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    client = PipelineClient(RunServiceSettings(pipeline_url=f"http://127.0.0.1:{server.server_port}/"))
    try:
        server.reply = (200, json.dumps(answer()).encode())  # type: ignore[attr-defined]
        assert client(PDF, "a b.pdf")["status"] == "ok"
        assert seen == {"path": "/invoices", "name": "a%20b.pdf", "body": PDF}
        for reply, message in [
            ((400, b'{"detail": "The body is not a PDF"}'), r"refused the file \(The body is not a PDF\)"),
            ((502, b"bad gateway"), r"refused the file \(HTTP 502\)"),
            ((200, b"not json"), "did not answer with JSON"),
            ((200, b'{"x": 1}'), "did not return an invoice"),
        ]:
            server.reply = reply  # type: ignore[attr-defined]
            with pytest.raises(ReadFailed, match=message):
                client(PDF, "a.pdf")
    finally:
        server.shutdown()
    with pytest.raises(PipelineDown, match="could not be reached"):
        PipelineClient(RunServiceSettings(pipeline_url="http://127.0.0.1:9", pipeline_timeout=2))(PDF, "a.pdf")
