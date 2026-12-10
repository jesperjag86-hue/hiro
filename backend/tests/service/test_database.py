"""The database's revisions (database/upgrade.py, Alembic) and the documents' bytes outside
the database (database/documents.py, integrations/documents.py). The same file in every AI app."""

from __future__ import annotations

import json
import secrets
from datetime import UTC, datetime, timedelta
from hashlib import sha256

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text, update

from database import RunStore, head
from database.__main__ import main as database_main
from integrations.documents import AzureBlobDocuments, FolderDocuments, document_store
from service.api import create_service
from service.settings import RunServiceSettings

PDF = b"%PDF-1.7\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
QUESTION = b"From: Anna Berg <anna@nordlys.test>\nSubject: Am I covered?\n\nIs water damage in the basement covered?\n"
FILES = {
    "HIRO": [("invoice.pdf", PDF, "application/pdf")],
    "HIPPO": [("policy.pdf", PDF, "application/pdf")],
    "HORSE": [("old.pdf", PDF, "application/pdf"), ("new.pdf", PDF + b"%new\n", "application/pdf")],
    "HARE": [("question.txt", QUESTION, "text/plain")],
}


def deliver(client):
    name = client.get("/health").json()["app"]
    boundary = f"----db{secrets.token_hex(8)}"
    body = b""
    for file, data, kind in FILES[name]:
        body += (f'--{boundary}\r\nContent-Disposition: form-data; name="files"; filename="{file}"\r\n'
                 f"Content-Type: {kind}\r\n\r\n").encode() + data + b"\r\n"
    body += (f'--{boundary}\r\nContent-Disposition: form-data; name="note"\r\nContent-Type: application/json\r\n\r\n'
             + json.dumps({"mail_id": "m1"}) + "\r\n").encode() + f"--{boundary}--\r\n".encode()
    answer = client.post("/inbox", content=body, headers={"Content-Type": f"multipart/form-data; boundary={boundary}",
                                                          "Authorization": "Bearer secret"})
    assert answer.status_code == 200, answer.text
    return {sha256(data).hexdigest(): data for _, data, _ in FILES[name]}


def service(tmp_path, **kw):
    settings = RunServiceSettings(database_url=f"sqlite:///{tmp_path}/runs.db", inbox_token="secret", **kw)
    return create_service(settings, start_worker=False)


def documents(store):
    with store.engine.connect() as c:
        return {r.sha256: r for r in c.execute(select(store.t.documents)).all()}


def test_a_new_database_gets_every_revision_and_a_stale_one_is_refused(tmp_path):
    url = f"sqlite:///{tmp_path}/runs.db"
    store = RunStore(url)
    assert store.migrated["revisions"][-1] == head()
    with store.engine.begin() as c:
        c.execute(text("UPDATE alembic_version SET version_num = '0001'"))  # as an older version left it
    with pytest.raises(RuntimeError, match="python -m database upgrade"):
        RunStore(url, migrate=False)  # Docker and Azure: the migrate step must run first
    assert RunStore(url).migrated["revisions"] == ["0002"]
    RunStore(url, migrate=False)  # now at the latest


def test_documents_go_to_the_document_store_and_come_back(tmp_path):
    folder = tmp_path / "documents"
    with TestClient(service(tmp_path, documents_url=f"file://{folder}")) as client:
        sent = deliver(client)
        store = client.app.state.store
        rows = documents(store)
        assert set(rows) == set(sent)
        for digest, row in rows.items():
            assert row.content is None and row.location == f"{digest[:2]}/{digest}"
            assert (folder / row.location).read_bytes() == sent[digest]
            assert store.document_bytes(row.content, row.location) == sent[digest]
        store.reset()  # the demo reset: the store's copies go with the rows
        assert not [p for p in folder.rglob("*") if p.is_file()]


def test_documents_in_the_database_move_out_checked(tmp_path):
    with TestClient(service(tmp_path)) as client:
        sent = deliver(client)
        assert all(row.content is not None for row in documents(client.app.state.store).values())
    folder = FolderDocuments(tmp_path / "documents")
    store = RunStore(f"sqlite:///{tmp_path}/runs.db", documents=folder)
    assert store.move_documents_out() == len(sent)
    assert store.move_documents_out() == 0  # safe to repeat
    for digest, row in documents(store).items():
        assert row.content is None and folder.get(row.location) == sent[digest]


def test_retention_removes_stored_documents_but_keeps_runs_and_reads(tmp_path):
    folder = tmp_path / "documents"
    with TestClient(service(tmp_path, documents_url=f"file://{folder}")) as client:
        sent = deliver(client)
        store = client.app.state.store
        assert store.remove_expired_documents(30) == 0  # not stored yet
        with store.engine.begin() as c:
            c.execute(update(store.t.runs).values(stored_at=datetime.now(UTC) - timedelta(days=10)))
        assert store.remove_expired_documents(0) == 0  # off
        assert store.remove_expired_documents(30) == 0  # stored too recently
        assert store.remove_expired_documents(7) == len(sent)
        for row in documents(store).values():
            assert row.content is None and row.location is None and row.removed_at is not None
        assert not [p for p in folder.rglob("*") if p.is_file()]
        assert len(client.get("/api/runs").json()["runs"]) >= 1  # the runs stay
        deliver(client)  # the same file again: its bytes come back
        for digest, row in documents(store).items():
            assert row.removed_at is None and store.document_bytes(row.content, row.location) == sent[digest]


def test_azure_blob_storage_with_a_fake_container():
    class Container:
        def __init__(self):
            self.blobs = {}

        def upload_blob(self, name, data, overwrite):
            self.blobs[name] = data

        def download_blob(self, name):
            return type("Download", (), {"readall": lambda _: self.blobs[name]})()

        def delete_blob(self, name):
            self.blobs.pop(name)

    container = Container()
    blobs = AzureBlobDocuments(container, prefix="hiro/")
    location = blobs.put("ab" + "0" * 62, b"%PDF")
    assert list(container.blobs) == ["hiro/ab/ab" + "0" * 62] and blobs.get(location) == b"%PDF"
    blobs.delete(location)
    assert container.blobs == {}


def test_documents_url():
    assert document_store("") is None
    assert isinstance(document_store("file:///data/documents"), FolderDocuments)
    with pytest.raises(ValueError):
        document_store("s3://bucket")
    with pytest.raises(ValueError):
        FolderDocuments("/data/documents").get("../../etc/passwd")


def test_python_m_database(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/runs.db")
    monkeypatch.setenv("DOCUMENTS_URL", f"file://{tmp_path}/documents")
    assert database_main(["status"]) == 1  # empty: not at the latest
    assert database_main(["upgrade", "retention"]) == 0
    assert database_main(["status"]) == 0 and f"latest {head()}" in capsys.readouterr().out
    assert database_main(["drop"]) == 2
