"""The check "Tax" on the run page (key "tax"): each line's tax against the country's rate for its cover.

Status: ok (green), bad (red: a person must look), warn (amber), none (not checked: the note
says why). Run for every read by invoices/review.py (Review.checks); shown by
frontend/src/components/Checks.tsx.
"""

from __future__ import annotations

from typing import Any

from .rules import RulesDefaults, _lines, _num

KEY = "tax"
LABEL = "Tax"


def check_tax(values: dict[str, Any], country: str | None, tax_rules: list[dict[str, Any]],
              rules: RulesDefaults) -> dict[str, Any]:
    lines = _lines(values)
    if not lines:
        return {"status": "none", "note": "No lines to check", "lines": []}
    by_cover = {r["cover"]: r for r in tax_rules if r["country"] == country}
    if not by_cover:
        return {"status": "none", "note": f"No tax rules for {country or 'this country'}", "lines": []}
    out, wrong, unchecked = [], 0, 0
    for i, line in enumerate(lines):
        rule = by_cover.get(str(line.get("cover") or ""))
        premium, tax = _num(line.get("premium")), _num(line.get("tax"))
        entry: dict[str, Any] = {"line": i, "cover": line.get("cover"), "rate_pct": None, "expected": None,
                                 "tax": tax, "ok": None}
        if rule is None or rule["rate_pct"] is None or premium is None or tax is None:
            unchecked += 1
        else:
            expected = round(premium * rule["rate_pct"] / 100, 2)
            ok = abs(expected - tax) <= rules.tax_tolerance
            entry.update(rate_pct=rule["rate_pct"], expected=expected, ok=ok)
            wrong += 0 if ok else 1
        out.append(entry)
    checked = len(lines) - unchecked
    if checked == 0:
        return {"status": "none", "note": f"No line's tax can be checked with {country}'s rules", "lines": out}
    note = (f"Tax right on all {checked} lines checked ({country})" if not wrong
            else f"Tax differs from {country}'s rate on {wrong} of {checked} lines")
    if unchecked:
        note += f"; {unchecked} not checked"
    return {"status": "bad" if wrong else "ok", "note": note, "lines": out}
