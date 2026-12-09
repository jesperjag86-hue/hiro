"""The premium index: does a premium invoice raise each policy's premium by no more than
its insurer's indexation?

HIRO's database keeps (runs/store.py):
    insurers            one row per insurer and index year: the range the premium may rise
                        from that year to the next (lowest and highest increase, in percent),
                        and the names the insurer goes by on invoices
    last_year_premiums  one row per insurer, policy and year: the premium before tax

When an invoice is read, check_premiums() compares every policy line with last year's
premium for the same insurer and policy number:
    within   the increase lies within the insurer's range   (green)
    outside  it does not                                    (red)
Fees, discounts and lines that are not insurance, or have no policy number, are not checked.
The invoice is green when every checked line is within, red when one is not, and not
checked when the insurer or the policies are unknown.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class InsurerIndex:
    name: str  # short name, as used in last_year_premiums: "Tryg"
    country: str
    increase_min_pct: float  # the lowest increase in the range, in percent
    increase_max_pct: float  # the highest
    aliases: tuple[str, ...] = ()  # other names on invoices: "Tryg Forsikring A/S"


@dataclass(frozen=True)
class PremiumIndexDefaults:
    """The insurers a new database starts with, for the increase from index_year to the year
    after. The ranges are EXAMPLES, not the insurers' published indexation: set the real
    figures (from each insurer's renewal or indexation notice) in the insurers table."""

    index_year: int = 2026
    tolerance_pct: float = 0.05  # increases this close to the range's ends count as within (rounding)
    not_checked: tuple[str, ...] = ("fee", "discount", "item")  # line covers that are not a policy premium
    insurers: tuple[InsurerIndex, ...] = field(default_factory=lambda: (
        # Denmark
        InsurerIndex("Tryg", "Denmark", 3.0, 6.0, ("Tryg Forsikring", "Tryg Forsikring A/S")),
        InsurerIndex("Topdanmark", "Denmark", 3.0, 6.0, ("Topdanmark Forsikring", "Topdanmark Forsikring A/S")),
        InsurerIndex("Codan", "Denmark", 3.5, 6.5, ("Codan Forsikring", "Codan Forsikring A/S")),
        InsurerIndex("Alm. Brand", "Denmark", 3.0, 5.5, ("Alm. Brand Forsikring", "Alm. Brand Forsikring A/S")),
        InsurerIndex("Gjensidige", "Denmark", 3.0, 6.0, ("Gjensidige Forsikring",)),
        InsurerIndex("If", "Nordic", 3.0, 6.0, ("If Skadeforsikring", "If Skadeförsäkring", "If P&C Insurance")),
        # Sweden
        InsurerIndex("Länsförsäkringar", "Sweden", 2.5, 5.5, ("Länsförsäkringar AB",)),
        InsurerIndex("Folksam", "Sweden", 2.5, 5.0, ("Folksam ömsesidig sakförsäkring",)),
        InsurerIndex("Trygg-Hansa", "Sweden", 3.0, 6.0, ("Trygg-Hansa Försäkring",)),
        # United Kingdom
        InsurerIndex("Aviva", "United Kingdom", 2.0, 5.0, ("Aviva Insurance Limited", "Aviva Insurance Ltd")),
        InsurerIndex("AXA", "United Kingdom", 2.5, 5.5, ("AXA Insurance UK", "AXA Insurance UK plc")),
        InsurerIndex("Allianz", "United Kingdom", 2.0, 5.0, ("Allianz Insurance", "Allianz Insurance plc")),
        InsurerIndex("Zurich", "United Kingdom", 2.5, 5.5, ("Zurich Insurance", "Zurich Insurance plc")),
        InsurerIndex("RSA", "United Kingdom", 3.0, 6.0, ("RSA Insurance", "Royal & Sun Alliance")),
        InsurerIndex("Hiscox", "United Kingdom", 2.5, 5.0, ("Hiscox Insurance", "Hiscox Insurance Company Limited")),
    ))


def find_insurer(issuer: str | None, insurers: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The insurer whose name or one of its aliases appears in the invoice's issuer, as whole
    words ("Tryg" is not "Trygg-Hansa"). The longest match wins."""
    if not issuer:
        return None
    best, best_len = None, 0
    for insurer in insurers:
        for name in [insurer["name"], *(insurer.get("aliases") or [])]:
            if len(name) > best_len and re.search(rf"(?<!\w){re.escape(name)}(?!\w)", issuer, re.IGNORECASE):
                best, best_len = insurer, len(name)
    return best


def check_premiums(
    values: dict[str, Any],
    insurers: list[dict[str, Any]],
    last_year: dict[tuple[str, str], dict[str, Any]],
    defaults: PremiumIndexDefaults,
) -> dict[str, Any] | None:
    """The premium index check of one read invoice, or None when it has no policy lines.
    insurers: the insurers table for the index year; last_year: (insurer, policy number) -> row."""
    lines = values.get("lines") if isinstance(values.get("lines"), list) else []
    policy_lines = [(i, line) for i, line in enumerate(lines)
                    if isinstance(line, dict) and line.get("policy_number")
                    and line.get("cover") not in defaults.not_checked]
    if not policy_lines:
        return None
    issuer = values.get("issuer")
    insurer = find_insurer(issuer, insurers)
    check: dict[str, Any] = {
        "issuer": issuer, "insurer": None, "year_from": defaults.index_year, "year_to": defaults.index_year + 1,
        "increase_min_pct": None, "increase_max_pct": None, "lines": [], "checked": 0, "outside": 0,
        "ok": None, "note": None,
    }
    if insurer is None:
        check["note"] = f"{issuer or 'The insurer'} is not in the premium index, so the premiums were not checked"
        return check
    low, high = float(insurer["increase_min_pct"]), float(insurer["increase_max_pct"])
    check.update(insurer=insurer["name"], increase_min_pct=low, increase_max_pct=high)
    for index, line in policy_lines:
        known = last_year.get((insurer["name"], str(line["policy_number"])))
        premium = line.get("premium")
        entry: dict[str, Any] = {"line": index, "policy_number": line["policy_number"], "premium": premium,
                                 "last_year": None, "increase_pct": None, "within": None}
        if known and isinstance(premium, (int, float)) and float(known["premium"]) > 0:
            last = float(known["premium"])
            increase = round((premium - last) / last * 100, 2)
            within = low - defaults.tolerance_pct <= increase <= high + defaults.tolerance_pct
            entry.update(last_year=last, increase_pct=increase, within=within)
            check["checked"] += 1
            check["outside"] += 0 if within else 1
        check["lines"].append(entry)
    if check["checked"] == 0:
        check["note"] = f"No premium from {defaults.index_year} is known for these {insurer['name']} policies"
    else:
        check["ok"] = check["outside"] == 0
        unknown = len(policy_lines) - check["checked"]
        check["note"] = (
            f"{check['checked']} {'policy' if check['checked'] == 1 else 'policies'} checked against "
            f"{insurer['name']}'s index ({low:g}–{high:g} %): "
            + ("all within" if check["ok"] else f"{check['outside']} outside")
            + (f"; {unknown} without a premium from {defaults.index_year}" if unknown else "")
        )
    return check


def with_premium_note(summary: str, check: dict[str, Any] | None) -> str:
    """The card's line, with the premiums that rose outside the index."""
    if not check or check.get("ok") is not False:
        return summary
    n = check["outside"]
    base = summary.removesuffix(" Ready to approve.").removesuffix(" Needs a manual check.")
    return (f"{base} {n} {'premium' if n == 1 else 'premiums'} rose outside {check['insurer']}'s index. "
            "Needs a manual check.")
