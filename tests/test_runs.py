"""The run service (runs/): HIRO inside Horizon. A fake pipeline and a fake Horizon:
no API is called, nothing leaves the test."""

from __future__ import annotations

import json
import secrets
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from runs.horizon import HttpAnswer
from runs.multipart import parse_form
from runs.reading import PipelineClient, PipelineDown, ReadFailed, result_line
from runs.service import create_service
from runs.settings import RunServiceSettings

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
    """Records the updates; set `down` to make it unreachable."""

    def __init__(self):
        self.calls: list[tuple[str, str, dict]] = []
        self.down = False

    def __call__(self, method, url, body, api_key):
        if self.down:
            raise ConnectionError("Horizon is down")
        assert api_key == "hz_hiro"
        self.calls.append((method, url, body))
        return HttpAnswer(201 if method == "POST" else 200, "{}")

    def updates(self, run_id):
        return [c[2] for c in self.calls if c[1].endswith(f"/api/v1/tasks/{run_id}")]


def settings(tmp_path: Path, **kw) -> RunServiceSettings:
    values = dict(
        data_dir=tmp_path / "data",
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
        assert deliver(client, [(name, PDF)]).json() == {"ok": True, "placed": [name]}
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
        assert first["result"] == "Total unknown, due 2026-12-20. amounts: no total found. Needs a manual check."

        assert client.post(f"/api/runs/{run_id}/read-again").json()["status"] == "STAGED"
        api.state.worker.run_once(wait=True)
        again = client.get(f"/api/runs/{run_id}").json()
        assert again["reads"] == 2 and again["result"] == "DKK 1,250.00, due 2026-12-20. Ready to approve."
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
    assert list((tmp_path / "data" / "pdfs").iterdir()) == []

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


def test_result_line():
    assert result_line(answer()) == ("DKK 1,250.00, due 2026-12-20. Ready to approve.", None)
    assert result_line(answer("partial"))[0] == "DKK 1,250.00, due 2026-12-20. Some values could not be read. Needs a manual check."
    assert result_line(answer(currency=None, due_date=None))[0] == "1,250.00. Ready to approve."
    line, error = result_line(answer("failed", ["parse: not a PDF"]))
    assert line == "Could not read the PDF: parse: not a PDF. Needs a manual check." and error == "parse: not a PDF"


def test_settings_come_from_environment_variables():
    s = RunServiceSettings.from_env({"PORT": "8001", "DEMO_MODE": "true", "PIPELINE_TIMEOUT": "30",
                                     "DATA_DIR": "/data", "RETRY_SECONDS": "1,2", "HORIZON_URL": ""})
    assert (s.port, s.demo_mode, s.pipeline_timeout, s.data_dir, s.retry_seconds) == (8001, True, 30.0, Path("/data"), (1, 2))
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
