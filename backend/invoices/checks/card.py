"""What the checks put on the card's line in Horizon: the notes of the checks that need a
person, and a warning in front when the invoice is due soon or overdue."""

from __future__ import annotations

from typing import Any


def card_notes(checks: dict[str, Any]) -> list[str]:
    """What the card's line says about the checks that need a person (the due date is added
    separately, as it changes every day)."""
    order = ("duplicate", "payment", "policy", "tax", "commission", "policies")
    return [checks[k]["note"] for k in order if k in checks and checks[k]["status"] in ("bad", "warn")]


def with_notes(summary: str, notes: list[str]) -> str:
    """The card's line with the checks' notes; any note means a person must check it."""
    if not notes:
        return summary
    base = summary.removesuffix(" Ready to approve.").removesuffix(" Needs a manual check.")
    return f"{base} {'. '.join(n.rstrip('.') for n in notes)}. Needs a manual check."


def with_due(summary: str, due: dict[str, Any] | None) -> str:
    """The card's line with a warning in front when the invoice is overdue or due soon."""
    if not due or due.get("status") not in ("bad", "warn"):
        return summary
    return f"⚠ {due['note'].removesuffix(' and not stored')}. {summary}"
