"""The runs, in SQLite (data_dir/runs.db), and the PDFs next to it (data_dir/pdfs/).

A run is one invoice PDF: received (STAGED), being read (RUNNING), read (READY),
stored by an employee (STORED). Its id is also the task id on Horizon's board,
so the card's link (/runs/<id>) finds it here.

The outbox table holds the updates for Horizon, sent in order (runs/horizon.py).
"""

from __future__ import annotations

import json
import os
import secrets
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Iterator


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def new_run_id() -> str:
    return f"hiro-{datetime.now(UTC):%Y%m%d}-{secrets.token_hex(4)}"


def schema() -> str:
    return """
    CREATE TABLE IF NOT EXISTS runs (
      n          INTEGER PRIMARY KEY AUTOINCREMENT,  -- order of arrival
      id         TEXT NOT NULL UNIQUE,               -- also the task id in Horizon
      title      TEXT NOT NULL,                      -- the PDF's file name
      status     TEXT NOT NULL,                      -- STAGED | RUNNING | READY | STORED
      source     TEXT,                               -- JSON: the mail it came from (mail_id, from, subject, url)
      answer     TEXT,                               -- JSON: the pipeline's answer (values, problems, steps)
      result     TEXT,                               -- the one line shown on Horizon's card
      error      TEXT,                               -- why reading failed, if it did
      reads      INTEGER NOT NULL DEFAULT 0,         -- how often it was read (Read again)
      created_at TEXT NOT NULL,
      started_at TEXT,
      ready_at   TEXT,
      stored_at  TEXT
    );
    CREATE TABLE IF NOT EXISTS outbox (
      n               INTEGER PRIMARY KEY AUTOINCREMENT,
      method          TEXT NOT NULL,
      path            TEXT NOT NULL,
      body            TEXT NOT NULL,
      created_at      TEXT NOT NULL,
      attempts        INTEGER NOT NULL DEFAULT 0,
      next_attempt_at TEXT,
      last_error      TEXT,
      state           TEXT NOT NULL DEFAULT 'pending'  -- pending | sent | failed
    );
    """


@dataclass(frozen=True)
class Run:
    id: str
    title: str
    status: str
    source: dict[str, Any] | None
    answer: dict[str, Any] | None
    result: str | None
    error: str | None
    reads: int
    created_at: str
    started_at: str | None
    ready_at: str | None
    stored_at: str | None

    @classmethod
    def from_row(cls, r: sqlite3.Row) -> Run:
        return cls(
            id=r["id"],
            title=r["title"],
            status=r["status"],
            source=json.loads(r["source"]) if r["source"] else None,
            answer=json.loads(r["answer"]) if r["answer"] else None,
            result=r["result"],
            error=r["error"],
            reads=r["reads"],
            created_at=r["created_at"],
            started_at=r["started_at"],
            ready_at=r["ready_at"],
            stored_at=r["stored_at"],
        )

    @property
    def mail_id(self) -> str | None:
        return (self.source or {}).get("mail_id")

    def to_json(self) -> dict[str, Any]:
        labels = {"STAGED": "Waiting", "RUNNING": "Reading", "READY": "Ready to store", "STORED": "Stored"}
        return {
            **asdict(self),
            "status_label": labels.get(self.status, self.status),
            "pdf_url": f"/api/runs/{self.id}/pdf",
        }


class RunStore:
    def __init__(self, data_dir: Path):
        self.data_dir = data_dir
        self.pdf_dir = data_dir / "pdfs"
        self.pdf_dir.mkdir(parents=True, exist_ok=True)
        self.path = data_dir / "runs.db"
        self._lock = threading.Lock()
        with self.conn() as c:
            c.executescript(schema())

    @contextmanager
    def conn(self) -> Iterator[sqlite3.Connection]:
        # One short connection per operation; the lock keeps the reading threads
        # and the web requests from writing at the same time.
        with self._lock:
            c = sqlite3.connect(self.path, timeout=10)
            c.row_factory = sqlite3.Row
            try:
                yield c
                c.commit()
            finally:
                c.close()

    # ---- runs ----
    def add(self, title: str, pdf: bytes, source: dict[str, Any] | None) -> Run:
        """A new PDF: kept as pdfs/<id>.pdf (complete or not at all), run STAGED."""
        run_id = new_run_id()
        tmp = self.pdf_dir / f".{run_id}.tmp"
        tmp.write_bytes(pdf)
        os.replace(tmp, self.pdf_path(run_id))
        with self.conn() as c:
            c.execute(
                "INSERT INTO runs (id, title, status, source, created_at) VALUES (?, ?, 'STAGED', ?, ?)",
                (run_id, title, json.dumps(source) if source else None, now_iso()),
            )
        return self.get(run_id)  # type: ignore[return-value]

    def pdf_path(self, run_id: str) -> Path:
        return self.pdf_dir / f"{run_id}.pdf"

    def get(self, run_id: str) -> Run | None:
        with self.conn() as c:
            row = c.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        return Run.from_row(row) if row else None

    def latest(self, limit: int = 100, mail_id: str | None = None) -> list[Run]:
        with self.conn() as c:
            if mail_id:
                rows = c.execute(
                    "SELECT * FROM runs WHERE json_extract(source, '$.mail_id') = ? ORDER BY n DESC LIMIT ?",
                    (mail_id, limit),
                ).fetchall()
            else:
                rows = c.execute("SELECT * FROM runs ORDER BY n DESC LIMIT ?", (limit,)).fetchall()
        return [Run.from_row(r) for r in rows]

    def waiting(self) -> list[Run]:
        """Runs to read, oldest first."""
        with self.conn() as c:
            rows = c.execute("SELECT * FROM runs WHERE status = 'STAGED' ORDER BY n").fetchall()
        return [Run.from_row(r) for r in rows]

    def _move(self, run_id: str, sql: str, args: tuple[Any, ...]) -> bool:
        with self.conn() as c:
            return c.execute(sql, (*args, run_id)).rowcount > 0

    def start(self, run_id: str) -> bool:
        """STAGED -> RUNNING. False if it is not waiting (already taken, or deleted)."""
        return self._move(
            run_id,
            "UPDATE runs SET status = 'RUNNING', started_at = ?, reads = reads + 1 WHERE id = ? AND status = 'STAGED'",
            (now_iso(),),
        )

    def finish(self, run_id: str, answer: dict[str, Any] | None, result: str, error: str | None) -> bool:
        """RUNNING -> READY. False if the run is gone (demo reset) or not running."""
        return self._move(
            run_id,
            "UPDATE runs SET status = 'READY', answer = ?, result = ?, error = ?, ready_at = ? "
            "WHERE id = ? AND status = 'RUNNING'",
            (json.dumps(answer) if answer is not None else None, result, error, now_iso()),
        )

    def read_again(self, run_id: str) -> bool:
        """READY -> STAGED: read the PDF again (with the settings in hyperparams.py now)."""
        return self._move(run_id, "UPDATE runs SET status = 'STAGED' WHERE id = ? AND status = 'READY'", ())

    def store(self, run_id: str) -> bool:
        """READY -> STORED: an employee checked the result. False if it was not READY."""
        return self._move(
            run_id, "UPDATE runs SET status = 'STORED', stored_at = ? WHERE id = ? AND status = 'READY'", (now_iso(),)
        )

    def back_to_waiting(self, run_id: str | None = None) -> int:
        """RUNNING -> STAGED: one run (the pipeline was not reachable), or all of them
        (after a restart: the runs that were being read are read again)."""
        with self.conn() as c:
            if run_id:
                return c.execute(
                    "UPDATE runs SET status = 'STAGED', reads = reads - 1 WHERE id = ? AND status = 'RUNNING'", (run_id,)
                ).rowcount
            return c.execute("UPDATE runs SET status = 'STAGED' WHERE status = 'RUNNING'").rowcount

    def open_count(self) -> int:
        with self.conn() as c:
            return c.execute("SELECT COUNT(*) FROM runs WHERE status != 'STORED'").fetchone()[0]

    def reset(self) -> None:
        """Demo reset: forgets every run, PDF and pending Horizon update."""
        with self.conn() as c:
            c.execute("DELETE FROM runs")
            c.execute("DELETE FROM outbox")
        for pdf in self.pdf_dir.iterdir():
            pdf.unlink(missing_ok=True)

    # ---- outbox (updates for Horizon) ----
    def enqueue(self, method: str, path: str, body: dict[str, Any]) -> None:
        with self.conn() as c:
            c.execute(
                "INSERT INTO outbox (method, path, body, created_at) VALUES (?, ?, ?, ?)",
                (method, path, json.dumps(body), now_iso()),
            )

    def pending(self) -> list[sqlite3.Row]:
        with self.conn() as c:
            return c.execute("SELECT * FROM outbox WHERE state = 'pending' ORDER BY n").fetchall()

    def outbox_result(self, n: int, state: str, attempts: int, error: str | None, next_attempt_at: str | None) -> None:
        with self.conn() as c:
            c.execute(
                "UPDATE outbox SET state = ?, attempts = ?, last_error = ?, next_attempt_at = ? WHERE n = ?",
                (state, attempts, error, next_attempt_at, n),
            )

    def retry_now(self) -> None:
        with self.conn() as c:
            c.execute("UPDATE outbox SET next_attempt_at = NULL WHERE state = 'pending'")
