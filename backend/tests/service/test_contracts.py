"""This app's side of the contracts in horizon/contracts (the same file in every AI app):
POST /inbox takes what the mail handler sends, the updates for Horizon's board match the
task API, and the flow, demo controls and health answer as the board expects.

The contracts are found next to this project (../horizon/contracts) or at HORIZON_CONTRACTS;
without them these tests are skipped, so the project still tests on its own."""

from __future__ import annotations

import json
import os
import secrets
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

from integrations.horizon import HttpAnswer
from service.api import create_service
from service.settings import RunServiceSettings

PROJECT = Path(__file__).resolve().parents[3]
DIR = Path(os.environ.get("HORIZON_CONTRACTS") or PROJECT.parent / "horizon" / "contracts")
if not (DIR / "tasks.openapi.yaml").is_file():
    pytest.skip(f"no contracts at {DIR} (set HORIZON_CONTRACTS)", allow_module_level=True)

DOCS = {name: yaml.safe_load((DIR / f"{name}.openapi.yaml").read_text()) for name in ("tasks", "inbox", "app")}
REGISTRY = Registry().with_resources(
    (name, Resource.from_contents(doc, default_specification=DRAFT202012)) for name, doc in DOCS.items())


def check(value, file: str, schema: str) -> None:
    validator = Draft202012Validator({"$ref": f"{file}#/components/schemas/{schema}"}, registry=REGISTRY,
                                     format_checker=Draft202012Validator.FORMAT_CHECKER)
    errors = [f"{'/'.join(map(str, e.absolute_path)) or '(top)'}: {e.message}" for e in validator.iter_errors(value)]
    assert not errors, f"{schema} does not match contracts/{file}.openapi.yaml: {errors}\n{json.dumps(value)[:500]}"


PDF = b"%PDF-1.7\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
QUESTION = b"From: Anna Berg <anna@nordlys.test>\nSubject: Am I covered?\n\nIs water damage in the basement covered?\n"
FILES = {  # what the mail handler hands each app (contracts/inbox.openapi.yaml, x-horizon-input)
    "HIRO": [("invoice.pdf", PDF, "application/pdf")],
    "HIPPO": [("policy.pdf", PDF, "application/pdf")],
    "HORSE": [("old.pdf", PDF, "application/pdf"), ("new.pdf", PDF, "application/pdf")],
    "HARE": [("question.txt", QUESTION, "text/plain")],
}
NOTE = {"mail_id": "m7", "from": "Nordlys <billing@nordlys.test>", "subject": "From the contract test",
        "received_at": "2026-12-09T09:30:00+00:00"}


class Board:
    """A fake Horizon that keeps what it was sent."""

    def __init__(self):
        self.calls = []

    def __call__(self, method, url, body, api_key):
        self.calls.append((method, url, body))
        external_id = body.get("externalId") or url.rsplit("/", 1)[-1]
        return HttpAnswer(201 if method == "POST" else 200, json.dumps({"externalId": external_id, "shortId": "c001"}))


@pytest.fixture
def app(tmp_path):
    board = Board()
    settings = RunServiceSettings(database_url=f"sqlite:///{tmp_path}/runs.db", horizon_url="http://horizon.test",
                                  horizon_api_key="hz", inbox_token="secret", demo_mode=True,
                                  demo_control_token="demo", public_url="http://app.test", retry_seconds=(0,))
    api = create_service(settings, send=board, start_worker=False)
    with TestClient(api) as client:
        yield client, api.state, board


def deliver(client, files, note):
    boundary = f"----contract{secrets.token_hex(8)}"
    body = b""
    for name, data, kind in files:
        body += (f'--{boundary}\r\nContent-Disposition: form-data; name="files"; filename="{name}"\r\n'
                 f"Content-Type: {kind}\r\n\r\n").encode() + data + b"\r\n"
    body += (f'--{boundary}\r\nContent-Disposition: form-data; name="note"\r\n'
             "Content-Type: application/json\r\n\r\n").encode() + json.dumps(note).encode() + b"\r\n"
    body += f"--{boundary}--\r\n".encode()
    return client.post("/inbox", content=body, headers={"Content-Type": f"multipart/form-data; boundary={boundary}",
                                                        "Authorization": "Bearer secret"})


def test_inbox_takes_what_the_mail_handler_sends_and_horizon_gets_valid_updates(app):
    client, state, board = app
    name = client.get("/health").json()["app"]
    check(NOTE, "inbox", "MailNote")
    answer = deliver(client, FILES[name], NOTE)
    assert answer.status_code == 200, answer.text
    check(answer.json(), "inbox", "Accepted")

    run = state.store.get(client.get("/api/runs").json()["runs"][0]["id"])
    state.horizon.reading(run)
    state.horizon.read(run, "Read: the contract test's summary")
    state.horizon.stored(run, "anna@howden.test")
    state.horizon.flush()
    sent = [(method, body) for method, _, body in board.calls]
    assert [m for m, _ in sent] == ["POST", "PATCH", "PATCH", "PATCH"]
    check(sent[0][1], "tasks", "CreateTask")
    assert sent[0][1]["mailTask"] == "mail-m7"  # takes over the mail's card
    for _, body in sent[1:]:
        check(body, "tasks", "UpdateTask")
    assert [b.get("status") for _, b in sent] == ["STAGED", "RUNNING", "READY", "DONE"]


def test_the_board_gets_the_flow_demo_controls_and_health_as_agreed(app):
    client, _, _ = app
    name = client.get("/health").json()["app"]
    check(client.get("/health").json(), "app", "Health")
    assert deliver(client, FILES[name], NOTE).status_code == 200
    run_id = client.get("/api/runs").json()["runs"][0]["id"]
    flow = client.get(f"/api/runs/{run_id}/flow").json()
    check(flow, "app", "Flow")
    assert {e["kind"] for e in flow["events"]} >= {"mail", "received"}
    token = {"x-demo-token": "demo"}
    check(client.get("/demo/status", headers=token).json(), "app", "DemoStatus")
    check(client.post("/demo/pause", headers=token).json(), "app", "DemoStatus")
    check(client.post("/demo/resume", headers=token).json(), "app", "DemoStatus")
    check(client.post("/demo/reset", headers=token).json(), "app", "DemoReset")
