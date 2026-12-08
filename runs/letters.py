"""A letter to the policyholder when premiums rose outside the insurer's index.

When the premium index check (runs/premiums.py) is red, HIRO drafts a short letter from the
broker to the policyholder: which policies rose more (or less) than the insurer's index, by
how much, and that the broker is looking into it with the insurer. An employee checks and
edits the draft, sends it from their own mail program, and marks it as sent; HIRO keeps the
text as sent, with who sent it and when (runs/store.py, table customer_letters). HIRO never
sends anything to a customer by itself.

The draft is a template (no LLM), in the insurer's language: Danish, Swedish, else English.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class LetterTexts:
    subject: str  # {invoice_number} {insurer}
    greeting: str  # {customer}
    intro: str  # {insurer} {year_to} {low} {high} {year_from}
    line: str  # {policy} {what} {last} {now} {currency} {increase}
    action: str  # {insurer}
    closing: str


@dataclass(frozen=True)
class LetterTemplates:
    languages: dict[str, LetterTexts] = field(default_factory=lambda: {
        "da": LetterTexts(
            subject="Præmieopkrævning {invoice_number} fra {insurer}: stigning på dine forsikringer",
            greeting="Kære {customer}",
            intro=("Vi har gennemgået {insurer}s præmieopkrævning for {year_to}. {insurer}s indeksregulering "
                   "fra {year_from} til {year_to} er {low}–{high} %, men på følgende forsikringer ændres præmien mere:"),
            line="- Police {policy}{what}: {currency} {last} i {year_from}, nu {currency} {now} ({increase})",
            action=("Vi tager kontakt til {insurer} for at få forklaret stigningen og vender tilbage til dig. "
                    "Du skal ikke foretage dig noget nu, men betal gerne opkrævningen til tiden, så dækningen fortsætter."),
            closing="Venlig hilsen",
        ),
        "sv": LetterTexts(
            subject="Premieavi {invoice_number} från {insurer}: höjning av era försäkringar",
            greeting="Hej {customer}",
            intro=("Vi har gått igenom premieavin från {insurer} för {year_to}. {insurer}s indexering "
                   "från {year_from} till {year_to} är {low}–{high} %, men på följande försäkringar ändras premien mer:"),
            line="- Försäkring {policy}{what}: {currency} {last} {year_from}, nu {currency} {now} ({increase})",
            action=("Vi kontaktar {insurer} för att få höjningen förklarad och återkommer till er. "
                    "Ni behöver inte göra något nu, men betala gärna avin i tid så att försäkringen fortsätter gälla."),
            closing="Med vänliga hälsningar",
        ),
        "en": LetterTexts(
            subject="Premium invoice {invoice_number} from {insurer}: increase on your policies",
            greeting="Dear {customer}",
            intro=("We have reviewed {insurer}'s premium invoice for {year_to}. {insurer}'s indexation from "
                   "{year_from} to {year_to} is {low}–{high} %, but on the following policies the premium changes by more:"),
            line="- Policy {policy}{what}: {currency} {last} in {year_from}, now {currency} {now} ({increase})",
            action=("We are contacting {insurer} to have the increase explained and will come back to you. "
                    "You do not need to do anything now, but please pay the invoice on time so your cover continues."),
            closing="Kind regards",
        ),
    })
    by_country: dict[str, str] = field(default_factory=lambda: {"Denmark": "da", "Sweden": "sv"})
    by_currency: dict[str, str] = field(default_factory=lambda: {"DKK": "da", "SEK": "sv"})
    signature: str = "Your insurance broker"  # replaced by the employee's name when known


def _number(value: float, language: str, decimals: int = 2) -> str:
    """25669.64 -> en 25,669.64 | da 25.669,64 | sv 25 669,64 (2.5 -> en 2.5, da/sv 2,5 with decimals=-1)."""
    text = f"{value:,.2f}" if decimals == 2 else f"{value:g}"
    if language == "da":
        text = text.replace(",", "_").replace(".", ",").replace("_", ".")
    elif language == "sv":
        text = text.replace(",", "\u00a0").replace(".", ",")
    return text


def draft_letter(
    values: dict[str, Any],
    check: dict[str, Any] | None,
    country: str | None,
    templates: LetterTemplates,
    signed_by: str | None = None,
) -> dict[str, Any] | None:
    """{language, subject, text} of the letter, or None when no premium rose outside the index."""
    if not check or check.get("ok") is not False:
        return None
    language = templates.by_country.get(country or "") or templates.by_currency.get(values.get("currency") or "", "en")
    t = templates.languages[language]
    lines = values.get("lines") if isinstance(values.get("lines"), list) else []
    common = {
        "insurer": check["insurer"], "year_from": check["year_from"], "year_to": check["year_to"],
        "low": _number(check["increase_min_pct"], language, -1), "high": _number(check["increase_max_pct"], language, -1),
        "currency": values.get("currency") or "", "invoice_number": values.get("invoice_number") or "",
    }
    policy_lines = []
    for entry in check["lines"]:
        if entry.get("within") is not False:
            continue
        line = lines[entry["line"]] if entry["line"] < len(lines) else {}
        what = ", ".join(x for x in (line.get("description"), line.get("insured_object")) if x)
        policy_lines.append(t.line.format(
            **common, policy=entry["policy_number"], what=f" ({what})" if what else "",
            last=_number(entry["last_year"], language), now=_number(entry["premium"], language),
            increase=("+" if entry["increase_pct"] > 0 else "") + _number(entry["increase_pct"], language, -1) + " %"))
    text = "\n\n".join([
        t.greeting.format(customer=values.get("customer") or "").rstrip() + ",",
        t.intro.format(**common),
        "\n".join(policy_lines),
        t.action.format(**common),
        f"{t.closing}\n{signed_by or templates.signature}",
    ])
    return {"language": language, "subject": t.subject.format(**common).replace("  ", " "), "text": text}
