"""HTTP API: send a PDF, get the result; nothing is written to disk."""

import os
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import hyperparams
from main import build_graph
from pipeline.app import AppSettings
from pipeline.server import create_app
from tests.conftest import get_config, unlimited
from tests.test_llamaparse import FakeLlamaParse


def files_under(path: Path) -> set[str]:
    return {str(p.relative_to(path)) for p in path.rglob("*")}


@pytest.fixture
def client(tmp_path, monkeypatch, mock_gemini):
    monkeypatch.chdir(tmp_path)  # anything written relative to cwd would show up here
    api = create_app(build_graph, get_config("llm"), AppSettings(max_upload_mb=1))
    return TestClient(api), tmp_path


def upload(c, path, content_type="application/pdf"):
    return c.post("/invoices", content=Path(path).read_bytes(), headers={"content-type": content_type})


def test_health(client):
    c, _ = client
    assert c.get("/health").json() == {"status": "ok"}


def test_upload_returns_result_and_stores_nothing(client, repo_root, sample_data):
    c, cwd = client
    before = files_under(cwd)
    r = upload(c, sample_data / "fjallgren_konsult_ab" / "faktura_2026-0318.pdf")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok" and body["problems"] == []
    inv = body["invoice"]["values"]
    assert (inv["invoice_date"], inv["due_date"], inv["currency"]) == ("2026-11-03", "2026-12-03", "SEK")
    assert (inv["net"], inv["vat"], inv["total"]) == (55460.0, 13865.0, 69325.0)
    assert {s["status"] for s in body["steps"].values()} == {"ok"}
    assert all("cache_path" not in s for s in body["steps"].values())
    # The answer says which settings made it: the same settings, the same hash.
    assert body["settings"]["params"]["dates"]["provider"] == "gemini" and len(body["settings"]["hash"]) == 16
    assert upload(c, sample_data / "acme_ab" / "invoice_2026_001.pdf").json()["settings"] == body["settings"]
    assert files_under(cwd) == before  # no run folder, no cache, no copy of the PDF


def test_same_pdf_twice_is_computed_twice(client, repo_root, sample_data):
    c, _ = client
    pdf = sample_data / "acme_ab" / "invoice_2026_001.pdf"
    upload(c, pdf)
    again = upload(c, pdf).json()
    assert {s["cache"] for s in again["steps"].values()} == {"miss"}


def test_rejects_non_pdf_and_too_large(client, tmp_path):
    c, _ = client
    txt = tmp_path / "x.txt"
    txt.write_text("hello")
    assert upload(c, txt).status_code == 400
    assert upload(c, txt, content_type="text/plain").status_code == 415
    big = tmp_path / "big.pdf"
    big.write_bytes(b"%PDF-1.7\n" + b"0" * (2 * 1024 * 1024))
    assert upload(c, big).status_code == 413


def test_broken_pdf_reports_failure(client, tmp_path):
    c, _ = client
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"%PDF-1.7\nnot really a pdf")
    body = upload(c, bad).json()
    assert body["status"] == "failed"
    assert body["steps"]["parse"]["status"] == "error"


def test_parallel_uploads(client, repo_root, sample_data):
    c, _ = client
    pdfs = sorted((sample_data).glob("*/*.pdf"))[:6]
    out = [None] * len(pdfs)

    def go(i, p):
        out[i] = upload(c, p).json()

    threads = [threading.Thread(target=go, args=(i, p)) for i, p in enumerate(pdfs)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert all(o["status"] == "ok" for o in out)


def test_llamaparse_gets_the_bytes(tmp_path, monkeypatch, sample_data, mock_gemini):
    monkeypatch.chdir(tmp_path)
    fake = FakeLlamaParse()
    api = create_app(build_graph, unlimited(hyperparams.PipelineConfig()), AppSettings(), llamaparse=fake)
    body = upload(TestClient(api), sample_data / "acme_ab" / "invoice_2026_001.pdf").json()
    assert body["status"] == "ok" and body["invoice"]["values"]["total"] == 15625.0
    assert isinstance(fake.calls[0], bytes) and fake.extra_info == {"file_name": "invoice.pdf"}
    assert os.listdir(tmp_path) == []


def test_request_reads_and_writes_no_files(sample_data, mock_gemini):
    """Record every file access (open, create, rename, delete) while requests
    are handled: there must be none, also for PDFs above multipart's 1 MB
    spooling limit and with the LlamaParse + Gemini path."""
    import sys

    watch = {"on": False, "events": []}
    file_events = {"open", "os.mkdir", "os.rename", "os.remove", "os.rmdir", "os.truncate",
                   "shutil.rmtree", "shutil.copyfile", "os.symlink", "os.link"}

    def hook(event, args):
        if watch["on"] and event in file_events:
            watch["events"].append((event, args[0] if args else None))

    sys.addaudithook(hook)  # cannot be removed; it only records while watch["on"]

    api = create_app(build_graph, unlimited(hyperparams.PipelineConfig()), AppSettings(), llamaparse=FakeLlamaParse())
    c = TestClient(api)
    upload(c, sample_data / "acme_ab" / "invoice_2026_001.pdf")  # warm-up (test client's first-request setup)

    pdf = (sample_data / "kobberkilde_aps" / "faktura_10427.pdf").read_bytes()
    big = pdf + b"\n%" + b"0" * (2 * 1024 * 1024)  # still a valid PDF, larger than 1 MB
    watch["on"] = True
    try:
        for body in (pdf, big):
            r = c.post("/invoices", content=body, headers={"content-type": "application/pdf"})
            assert r.status_code == 200 and r.json()["status"] == "ok"
    finally:
        watch["on"] = False
    assert watch["events"] == []


def test_response_is_documented_and_file_name_decoded(client, sample_data):
    c, _ = client
    schema = c.get("/openapi.json").json()
    response = schema["paths"]["/invoices"]["post"]["responses"]["200"]["content"]["application/json"]["schema"]
    assert response == {"$ref": "#/components/schemas/InvoiceResponse"}
    assert {"status", "invoice", "steps", "problems", "settings"} <= set(schema["components"]["schemas"]["InvoiceResponse"]["properties"])

    from urllib.parse import quote
    pdf = (sample_data / "acme_ab" / "invoice_2026_001.pdf").read_bytes()
    r = c.post("/invoices", content=pdf, headers={"content-type": "application/pdf", "x-filename": quote("faktura æø.pdf")})
    assert r.json()["invoice"]["pdf_path"] == "faktura æø.pdf"


def test_serve_mode_does_not_read_dotenv(tmp_path, monkeypatch):
    from pipeline import app as app_module

    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("LLAMA_CLOUD_API_KEY=from-file\n")
    monkeypatch.setattr(app_module, "serve", lambda *a: None, raising=False)
    import pipeline.server as server
    monkeypatch.setattr(server, "serve", lambda api, host, port: None)
    from pipeline.app import cli
    from types import SimpleNamespace
    assert cli(build_graph, SimpleNamespace(PipelineConfig=lambda: get_config("llm")), ["--serve"]) == 0
    assert "LLAMA_CLOUD_API_KEY" not in os.environ


def test_read_only_check(monkeypatch, tmp_path):
    import os as os_module

    from pipeline import server

    ro, rw = tmp_path / "ro", tmp_path / "rw"
    ro.mkdir()
    rw.mkdir()

    def fake_statvfs(path):
        flag = os_module.ST_RDONLY if str(path).startswith(str(ro)) else 0
        return type("S", (), {"f_flag": flag})()

    monkeypatch.setattr(server.os, "statvfs", fake_statvfs)
    assert server.writable_locations([str(ro), str(rw), str(tmp_path / "missing")]) == [str(rw)]

    monkeypatch.chdir(rw)
    with pytest.raises(SystemExit, match="must be read-only"):
        server.require_read_only_filesystem()
