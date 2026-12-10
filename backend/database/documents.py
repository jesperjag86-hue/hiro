"""The documents' bytes (the PDFs or mails): in the document store when there is one
(DOCUMENTS_URL: a folder, or Azure Blob Storage; integrations/documents.py), else in the
database (documents.content: tests, local development, databases from before).

    documents.content     the bytes, when they are in the database
    documents.location    where they are in the document store (content is then NULL)
    documents.removed_at  retention removed them (DOCUMENT_RETENTION_DAYS); the row, the run
                          and every read stay: a read is never deleted
"""

from __future__ import annotations

from datetime import UTC, timedelta
from hashlib import sha256
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.engine import Engine

from .connection import now
from .tables import Schema


class DocumentGone(Exception):
    """The bytes were removed (retention) or are missing from the document store."""


class DocumentQueries:
    engine: Engine
    t: Schema
    documents: Any  # integrations.documents.DocumentStore, or None

    def document_values(self, digest: str, data: bytes) -> dict[str, Any]:
        """The documents row's content/location for new bytes: written to the store first."""
        if self.documents is None:
            return {"content": data}
        return {"content": None, "location": self.documents.put(digest, data)}

    def document_bytes(self, content: Any, location: str | None) -> bytes | None:
        """A documents row's bytes, wherever they are; None when retention removed them."""
        if content is not None:
            return bytes(content)
        if location and self.documents is not None:
            return self.documents.get(location)
        return None

    def forget_document_files(self) -> int:
        """Demo reset: deletes the store's copies before the rows go. Returns how many."""
        if self.documents is None:
            return 0
        t = self.t
        with self.engine.connect() as c:
            locations = [r[0] for r in c.execute(select(t.documents.c.location).where(t.documents.c.location.is_not(None)))]
        for location in locations:
            self.documents.delete(location)
        return len(locations)

    def move_documents_out(self) -> int:
        """The bytes still in the database go to the document store, one at a time: written,
        read back and checked against their SHA-256 before content is emptied. Safe to repeat."""
        if self.documents is None:
            return 0
        t, moved = self.t, 0
        while True:
            with self.engine.connect() as c:
                row = c.execute(select(t.documents.c.sha256, t.documents.c.content)
                                .where(t.documents.c.content.is_not(None)).limit(1)).first()
            if row is None:
                return moved
            digest, data = row[0], bytes(row[1])
            location = self.documents.put(digest, data)
            if sha256(self.documents.get(location)).hexdigest() != digest:
                raise RuntimeError(f"The document store returned other bytes for {digest}: nothing was emptied")
            with self.engine.begin() as c:
                c.execute(update(t.documents).where(t.documents.c.sha256 == digest).values(content=None, location=location))
            moved += 1

    def remove_expired_documents(self, days: int) -> int:
        """Retention: the bytes of documents whose runs were all stored more than `days` ago
        are removed (store and database); the rows stay, marked removed_at. 0 days: nothing."""
        if days <= 0:
            return 0
        t, removed = self.t, 0
        cutoff = now() - timedelta(days=days)
        sha_columns = [c for c in t.runs.columns if c.name.endswith("sha256")]  # one, or old/new (HORSE)
        with self.engine.connect() as c:
            candidates = c.execute(select(t.documents.c.sha256, t.documents.c.location)
                                   .where(t.documents.c.removed_at.is_(None))).all()
            runs = c.execute(select(t.runs.c.stored_at, *sha_columns)).all()
        uses: dict[str, list] = {}
        for run in runs:
            for digest in run[1:]:
                if digest:
                    uses.setdefault(digest, []).append(run[0])
        for digest, location in candidates:
            stored = uses.get(digest) or []
            stored = [w.replace(tzinfo=UTC) if w is not None and w.tzinfo is None else w for w in stored]  # SQLite: no zone
            if not stored or any(when is None or when > cutoff for when in stored):
                continue  # not stored yet, or stored too recently (by any of its runs)
            if location and self.documents is not None:
                self.documents.delete(location)
            with self.engine.begin() as c:
                c.execute(update(t.documents).where(t.documents.c.sha256 == digest)
                          .values(content=None, location=None, removed_at=now()))
            removed += 1
        return removed

    def restore_document(self, c: Any, digest: str, data: bytes) -> None:
        """The same document arrives again after retention removed its bytes: they come back."""
        t = self.t
        c.execute(update(t.documents).where(t.documents.c.sha256 == digest, t.documents.c.removed_at.is_not(None))
                  .values(removed_at=None, **self.document_values(digest, data)))
