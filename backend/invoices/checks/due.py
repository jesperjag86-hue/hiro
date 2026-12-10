"""The check "Payment date" on the run page (key "due"): the payment date: due soon, or overdue while the result is not stored.

Status: ok (green), bad (red: a person must look), warn (amber), none (not checked: the note
says why). Run for every read by invoices/review.py (Review.checks); shown by
frontend/src/components/Checks.tsx.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from .rules import RulesDefaults

KEY = "due"
LABEL = "Payment date"


def check_due(values: dict[str, Any], stored: bool, today: date, rules: RulesDefaults) -> dict[str, Any]:
    raw = values.get("due_date")
    try:
        due = date.fromisoformat(str(raw)) if raw else None
    except ValueError:
        due = None
    if due is None:
        return {"status": "none", "note": "No payment date", "due_date": None, "days": None}
    days = (due - today).days
    base = {"due_date": due.isoformat(), "days": days}
    if stored:
        return {**base, "status": "ok", "note": f"Stored; due {due.isoformat()}"}
    if days < 0:
        return {**base, "status": "bad", "note": f"Overdue since {due.isoformat()} ({-days} days) and not stored"}
    if days <= rules.due_warning_days:
        when = "today" if days == 0 else "tomorrow" if days == 1 else f"in {days} days"
        return {**base, "status": "warn", "note": f"Due {when} ({due.isoformat()}) and not stored"}
    return {**base, "status": "ok", "note": f"Due {due.isoformat()} (in {days} days)"}
