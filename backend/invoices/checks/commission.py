"""The check "Commission" on the run page (key "commission"): the broker's expected commission per line, against a commission line on the invoice.

Status: ok (green), bad (red: a person must look), warn (amber), none (not checked: the note
says why). Run for every read by invoices/review.py (Review.checks); shown by
frontend/src/components/Checks.tsx.
"""

from __future__ import annotations

import re
from typing import Any

from .rules import RulesDefaults, _lines, _num

KEY = "commission"
LABEL = "Commission"


def commission_rate(insurer: str | None, cover: str | None, rates: list[dict[str, Any]]) -> float | None:
    """The most specific rate: insurer and cover, insurer, cover, then the default."""
    table = {(r["insurer"], r["cover"]): r["rate_pct"] for r in rates}
    for key in ((insurer, cover), (insurer, "*"), ("*", cover), ("*", "*")):
        if key in table:
            return float(table[key])
    return None


def check_commission(values: dict[str, Any], insurer: str | None, rates: list[dict[str, Any]],
                     rules: RulesDefaults) -> dict[str, Any]:
    lines = _lines(values)
    words = re.compile("|".join(rules.commission_words), re.IGNORECASE)
    stated_lines = [i for i, l in enumerate(lines) if words.search(str(l.get("description") or ""))]
    out, total = [], 0.0
    for i, line in enumerate(lines):
        premium = _num(line.get("premium"))
        if i in stated_lines or premium is None or line.get("cover") == "item":
            continue
        rate = commission_rate(insurer, line.get("cover"), rates)
        if rate is None:
            continue
        commission = round(premium * rate / 100, 2)
        total += commission
        out.append({"line": i, "cover": line.get("cover"), "rate_pct": rate, "commission": commission})
    if not out:
        return {"status": "none", "note": "No premium lines to work out a commission for", "lines": [],
                "expected": None, "stated": None}
    total = round(total, 2)
    currency = values.get("currency") or ""
    result = {"lines": out, "expected": total, "stated": None, "currency": currency}
    if stated_lines:
        stated = round(sum(abs(_num(lines[i].get("amount")) or 0.0) for i in stated_lines), 2)
        ok = abs(stated - total) <= max(1.0, total * 0.005)
        result.update(stated=stated, status="ok" if ok else "bad",
                      note=(f"Commission {currency} {stated:,.2f} as agreed" if ok else
                            f"Commission on the invoice {currency} {stated:,.2f}, agreed {currency} {total:,.2f}"))
    else:
        result.update(status="ok", note=f"Expected commission {currency} {total:,.2f} (the invoice states none)")
    return result
