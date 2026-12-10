"""The service serves the web page and forwards the page's other /api calls to the
pipeline (service/web.py): one container instead of nginx + the service."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from service.api import create_service
from service.settings import RunServiceSettings
from service.web import add_web


class FakePipelineServer(BaseHTTPRequestHandler):
    def _answer(self):
        size = int(self.headers.get("content-length") or 0)
        body = self.rfile.read(size) if size else b""
        status = 404 if self.path.startswith("/missing") else 200
        data = json.dumps({"method": self.command, "path": self.path, "bytes": len(body),
                           "type": self.headers.get("content-type")}).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = _answer

    def log_message(self, *args):
        pass


@pytest.fixture
def pipeline():
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakePipelineServer)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


@pytest.fixture
def web(tmp_path):
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<html>the page</html>")
    (tmp_path / "assets" / "app-123.js").write_text("console.log(1)")
    (tmp_path / "favicon.svg").write_text("<svg/>")
    return tmp_path


def client_for(web, pipeline, max_body_mb=1.0):
    api = FastAPI()

    @api.get("/api/runs")
    def runs():
        return {"runs": []}

    add_web(api, web_dir=str(web), pipeline_url=pipeline, timeout=5, max_body_mb=max_body_mb)
    return TestClient(api)


def test_the_page_and_its_files(web, pipeline):
    client = client_for(web, pipeline)
    for path in ("/", "/runs", "/runs/x-1"):  # the single page's own paths
        r = client.get(path)
        assert r.status_code == 200 and "the page" in r.text and r.headers["cache-control"] == "no-cache"
    r = client.get("/assets/app-123.js")
    assert r.text == "console.log(1)" and "immutable" in r.headers["cache-control"]
    assert client.get("/favicon.svg").text == "<svg/>"
    assert "the page" in client.get("/../../etc/passwd").text  # never outside WEB_DIR


def test_the_services_own_routes_win_and_the_rest_goes_to_the_pipeline(web, pipeline):
    client = client_for(web, pipeline)
    assert client.get("/api/runs").json() == {"runs": []}
    r = client.post("/api/invoices?x=1", content=b"%PDF-1.7", headers={"Content-Type": "application/pdf"})
    assert r.json() == {"method": "POST", "path": "/invoices?x=1", "bytes": 8, "type": "application/pdf"}
    assert client.get("/api/health").json()["path"] == "/health"
    assert client.get("/api/missing").status_code == 404  # the pipeline's errors are passed on


def test_too_large_and_pipeline_down(web, pipeline):
    client = client_for(web, pipeline, max_body_mb=0.001)
    assert client.post("/api/invoices", content=b"x" * 2000).status_code == 413
    down = client_for(web, "http://127.0.0.1:9")  # nothing listens there
    assert down.get("/api/health").status_code == 502


def test_without_web_dir_nothing_is_added(tmp_path):
    api = FastAPI()
    add_web(api, web_dir="", pipeline_url="http://x", timeout=1, max_body_mb=1)
    assert TestClient(api).get("/").status_code == 404


def test_the_service_serves_its_page(tmp_path, web, pipeline):
    settings = RunServiceSettings(database_url=f"sqlite:///{tmp_path}/runs.db", web_dir=str(web), pipeline_url=pipeline)
    with TestClient(create_service(settings, start_worker=False)) as client:
        assert "the page" in client.get("/runs/abc").text
        assert client.get("/api/runs").json()["runs"] == []  # the service's own route
        assert client.get("/health").status_code == 200
        assert client.get("/api/health").json()["path"] == "/health"  # the pipeline's
