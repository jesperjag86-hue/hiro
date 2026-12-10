"""The outbox: the updates for Horizon, sent in order (integrations/horizon.py)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import insert, select, update
from sqlalchemy.engine import Engine

from .connection import iso, now
from .tables import Schema


class OutboxQueries:
    """The outbox: the updates for Horizon, sent in order (integrations/horizon.py)."""

    engine: Engine
    t: Schema

    # ---- outbox (updates for Horizon) ----
    def enqueue(self, method: str, path: str, body: dict[str, Any]) -> None:
        with self.engine.begin() as c:
            c.execute(insert(self.t.outbox).values(method=method, path=path, body=body, created_at=now(),
                                                   attempts=0, state="pending"))

    def pending(self) -> list[dict[str, Any]]:
        t = self.t
        with self.engine.connect() as c:
            rows = c.execute(select(t.outbox).where(t.outbox.c.state == "pending").order_by(t.outbox.c.n)).mappings().all()
        return [{**r, "next_attempt_at": iso(r["next_attempt_at"])} for r in rows]

    def outbox_result(self, n: int, state: str, attempts: int, error: str | None, next_attempt_at: str | None) -> None:
        t = self.t
        with self.engine.begin() as c:
            c.execute(update(t.outbox).where(t.outbox.c.n == n).values(
                state=state, attempts=attempts, last_error=error,
                next_attempt_at=datetime.fromisoformat(next_attempt_at) if next_attempt_at else None))

    def retry_now(self) -> None:
        t = self.t
        with self.engine.begin() as c:
            c.execute(update(t.outbox).where(t.outbox.c.state == "pending").values(next_attempt_at=None))
