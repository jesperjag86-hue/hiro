"""Date extractor node: parsed text -> invoice date and due date (ISO 8601)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import re
from dataclasses import dataclass
from datetime import date, datetime

from pydantic import BaseModel, Field

from ..params import render_prompt, require_llm_settings
from . import NodeOutput

if TYPE_CHECKING:
    from hyperparams import DateParams

@dataclass(frozen=True)
class DateRules:
    """Labels and date formats used by the rule-based extractor (and to
    normalise LLM output). Changing any of them is a code change: bump
    this node's version in graph.invoice_nodes()."""

    invoice_labels: str = r"invoice\s+date|date\s+of\s+issue|issue\s+date|fakturadato|fakturadatum"
    due_labels: str = r"due\s+date|payment\s+due|forfaldsdato|betalingsfrist|förfallodatum|forfallsdato"
    # Month names per month number (index + 1).
    months: tuple[tuple[str, ...], ...] = (
        ("jan", "january", "januar", "januari"),
        ("feb", "february", "februar", "februari"),
        ("mar", "march", "marts", "mars"),
        ("apr", "april"),
        ("may", "maj", "mai"),
        ("jun", "june", "juni"),
        ("jul", "july", "juli"),
        ("aug", "august", "augusti"),
        ("sep", "sept", "september"),
        ("oct", "october", "okt", "oktober"),
        ("nov", "november"),
        ("dec", "december", "des", "desember"),
    )
    # (pattern, field order). Day first, as is usual on Nordic and European invoices.
    numeric: tuple[tuple[str, str], ...] = (
        (r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", "ymd"),
        (r"\b(\d{1,2})[./-](\d{1,2})[./-](\d{4})\b", "dmy"),
    )
    day_month_year: str = r"\b(\d{1,2})\.?\s+([A-Za-zæøåäö]+)\.?\s+(\d{4})\b"
    month_day_year: str = r"\b([A-Za-z]+)\.?\s+(\d{1,2}),?\s+(\d{4})\b"

    def month_number(self, name: str) -> int | None:
        name = name.lower()
        for number, names in enumerate(self.months, start=1):
            if name in names:
                return number
        return None


class InvoiceDates(BaseModel):
    invoice_date: str | None = Field(description="Invoice issue date, YYYY-MM-DD, or null")
    due_date: str | None = Field(description="Payment due date, YYYY-MM-DD, or null")


def parse_date(text: str, rules: DateRules | None = None) -> date | None:
    """Return the first date found in ``text``."""
    rules = rules or DateRules()
    candidates: list[tuple[int, date]] = []
    for pattern, order in rules.numeric:
        for m in re.finditer(pattern, text):
            a, b, c = (int(g) for g in m.groups())
            y, mo, d = (a, b, c) if order == "ymd" else (c, b, a)
            try:
                candidates.append((m.start(), date(y, mo, d)))
            except ValueError:
                pass
    for m in re.finditer(rules.day_month_year, text):
        mo = rules.month_number(m.group(2))
        if mo:
            try:
                candidates.append((m.start(), date(int(m.group(3)), mo, int(m.group(1)))))
            except ValueError:
                pass
    for m in re.finditer(rules.month_day_year, text):
        mo = rules.month_number(m.group(1))
        if mo:
            try:
                candidates.append((m.start(), date(int(m.group(3)), mo, int(m.group(2)))))
            except ValueError:
                pass
    return min(candidates)[1] if candidates else None


def _find_labelled(text: str, labels: str, rules: DateRules) -> str | None:
    pattern = re.compile(rf"(?:{labels})\s*:?\s*(.*)", re.IGNORECASE)
    for line in text.splitlines():
        m = pattern.search(line)
        if m:
            found = parse_date(m.group(1), rules)
            if found:
                return found.isoformat()
    return None


def extract_dates_rules(text: str, rules: DateRules | None = None) -> dict:
    rules = rules or DateRules()
    return {
        "invoice_date": _find_labelled(text, rules.invoice_labels, rules),
        "due_date": _find_labelled(text, rules.due_labels, rules),
    }


def _normalize_iso(value: str | None, rules: DateRules) -> str | None:
    if not value:
        return None
    try:
        return datetime.strptime(value.strip(), "%Y-%m-%d").date().isoformat()
    except ValueError:
        parsed = parse_date(value, rules)
        return parsed.isoformat() if parsed else None


def extract_dates(parsed: dict, params: DateParams, rt, rules: DateRules | None = None) -> NodeOutput:
    rules = rules or DateRules()
    text = parsed["text"]
    if params.method == "rules":
        return NodeOutput(result=extract_dates_rules(text, rules))
    if params.method != "llm":
        raise ValueError(f"Unknown date extraction method '{params.method}'")
    require_llm_settings(params)

    res = rt.call_llm(
        provider=params.provider,
        model=params.model,
        system=params.system_prompt,
        prompt=render_prompt(params.prompt, text),
        schema=InvoiceDates,
    )
    out = res.output
    return NodeOutput(
        result={
            "invoice_date": _normalize_iso(out.invoice_date, rules),
            "due_date": _normalize_iso(out.due_date, rules),
        },
        input_tokens=res.input_tokens,
        output_tokens=res.output_tokens,
    )
