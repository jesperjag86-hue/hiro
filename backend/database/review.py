"""What employees add before storing: corrections (and letters)."""

from __future__ import annotations

from dataclasses import field
from typing import Any

from sqlalchemy import func, insert, select, text
from sqlalchemy.engine import Engine

from .connection import iso, now
from .tables import Schema


class ReviewQueries:
    """What employees add before storing: corrections (and letters)."""

    engine: Engine
    t: Schema

    # ---- corrections (invoices/corrections.py) ----
    def add_corrections(self, run_id: str, read_number: int, rows: list[dict[str, Any]], by: str | None) -> None:
        with self.engine.begin() as c:
            for row in rows:
                c.execute(insert(self.t.corrections).values(
                    run_id=run_id, read_number=read_number, field=row["field"], read_value=row.get("read_value"),
                    new_value=row["new_value"], corrected_by=by, corrected_at=now()))

    def corrections(self, run_id: str, read_number: int | None = None) -> list[dict[str, Any]]:
        t = self.t
        query = select(t.corrections).where(t.corrections.c.run_id == run_id)
        if read_number is not None:
            query = query.where(t.corrections.c.read_number == read_number)
        with self.engine.connect() as c:
            rows = c.execute(query.order_by(t.corrections.c.n)).mappings().all()
        return [{"read_number": r["read_number"], "field": r["field"], "read_value": r["read_value"],
                 "new_value": r["new_value"], "corrected_by": r["corrected_by"],
                 "corrected_at": iso(r["corrected_at"])} for r in rows]

    def correction_counts(self) -> dict[str, Any]:
        """For the accuracy per field: the runs read and stored, and per field how many of
        them an employee corrected."""
        t = self.t
        with self.engine.connect() as c:
            stored = c.execute(select(func.count()).select_from(t.runs).where(t.runs.c.status == "STORED")).scalar() or 0
            rows = c.execute(select(t.corrections.c.run_id, t.corrections.c.field)
                             .join(t.runs, t.runs.c.id == t.corrections.c.run_id)
                             .where(t.runs.c.status == "STORED")).all()
        return {"stored_runs": stored, "corrected": [(run_id, field) for run_id, field in rows]}

    # ---- letters to policyholders (invoices/letters.py) ----
    def add_letter(self, run_id: str, subject: str, text: str, by: str | None) -> None:
        with self.engine.begin() as c:
            c.execute(insert(self.t.customer_letters).values(run_id=run_id, subject=subject, text=text, sent_by=by,
                                                             sent_at=now()))

    def letters(self, run_id: str) -> list[dict[str, Any]]:
        t = self.t
        with self.engine.connect() as c:
            rows = c.execute(select(t.customer_letters).where(t.customer_letters.c.run_id == run_id)
                             .order_by(t.customer_letters.c.n)).mappings().all()
        return [{"subject": r["subject"], "text": r["text"], "sent_by": r["sent_by"], "sent_at": iso(r["sent_at"])}
                for r in rows]
