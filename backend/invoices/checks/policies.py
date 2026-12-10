"""The check "Policies since last year" on the run page (key "policies"): policies billed last year that are missing now, and new ones.

Status: ok (green), bad (red: a person must look), warn (amber), none (not checked: the note
says why). Run for every read by invoices/review.py (Review.checks); shown by
frontend/src/components/Checks.tsx.
"""

from __future__ import annotations

from typing import Any

from .rules import RulesDefaults, _lines

KEY = "policies"
LABEL = "Policies since last year"


def check_policies(values: dict[str, Any], insurer: str | None, last_year: list[dict[str, Any]],
                   rules: RulesDefaults) -> dict[str, Any]:
    """last_year: the insurer's premiums from last year. The policyholder's policies last year
    are those of the policyholder(s) the invoice's policies belonged to."""
    if not insurer:
        return {"status": "none", "note": "The insurer is not in the premium index", "missing": [], "new": []}
    on_invoice = {str(l["policy_number"]) for l in _lines(values)
                  if l.get("policy_number") and l.get("cover") not in rules.not_policies}
    if not on_invoice:
        return {"status": "none", "note": "No policy lines", "missing": [], "new": []}
    known = {r["policy_number"]: r for r in last_year}
    customer = str(values.get("customer") or "").strip().casefold()
    holders = {str(known[p]["policyholder"] or "").casefold() for p in on_invoice if p in known}
    if customer:
        holders.add(customer)
    holders.discard("")
    theirs = [r for r in last_year if str(r.get("policyholder") or "").casefold() in holders]
    missing = [{"policy_number": r["policy_number"], "premium": r["premium"], "currency": r.get("currency"),
                "description": r.get("description")} for r in theirs if r["policy_number"] not in on_invoice]
    new = sorted(p for p in on_invoice if p not in known)
    if not theirs:
        return {"status": "none", "note": "None of these policies were billed last year", "missing": [], "new": new}
    parts = []
    if missing:
        parts.append(f"{len(missing)} {'policy' if len(missing) == 1 else 'policies'} from last year not on this invoice")
    if new:
        parts.append(f"{len(new)} new {'policy' if len(new) == 1 else 'policies'}")
    return {"status": "warn" if missing or new else "ok",
            "note": "; ".join(parts) or "The same policies as last year", "missing": missing, "new": new}
