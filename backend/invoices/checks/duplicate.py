"""The check "Duplicate" on the run page (key "duplicate"): the same PDF, or the same insurer and invoice number, in another run.

Status: ok (green), bad (red: a person must look), warn (amber), none (not checked: the note
says why). Run for every read by invoices/review.py (Review.checks); shown by
frontend/src/components/Checks.tsx.
"""

from __future__ import annotations

from typing import Any

KEY = "duplicate"
LABEL = "Duplicate"


def check_duplicate(others: list[dict[str, Any]]) -> dict[str, Any]:
    """others: other runs of the same PDF or the same insurer and invoice number."""
    if not others:
        return {"status": "ok", "note": "No other run of this invoice", "runs": []}
    first = others[0]
    card = f" (#{first['task_short_id']})" if first.get("task_short_id") else ""
    return {"status": "bad", "runs": others,
            "note": f"Possible duplicate of {first['title']}{card}: {first['reason']}"
                    + (f", and {len(others) - 1} more" if len(others) > 1 else "")}
