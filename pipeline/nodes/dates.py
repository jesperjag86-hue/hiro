"""Date extractor node: parsed text -> invoice date and due date (ISO 8601)."""

from __future__ import annotations

import re
from datetime import date, datetime

from pydantic import BaseModel, Field

from ..hyperparams import DateParams
from ..runtime import load_prompt
from . import NodeOutput

INVOICE_LABELS = r"invoice\s+date|date\s+of\s+issue|issue\s+date|fakturadato|fakturadatum"
DUE_LABELS = r"due\s+date|payment\s+due|forfaldsdato|betalingsfrist|förfallodatum|forfallsdato"

_MONTHS = {
    m: i
    for i, names in enumerate(
        [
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
        ],
        start=1,
    )
    for m in names
}

_NUMERIC = [
    (re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b"), "ymd"),
    # Day first, as is usual on Nordic and European invoices.
    (re.compile(r"\b(\d{1,2})[./-](\d{1,2})[./-](\d{4})\b"), "dmy"),
]
_DAY_MONTH_YEAR = re.compile(r"\b(\d{1,2})\.?\s+([A-Za-zæøåäö]+)\.?\s+(\d{4})\b")
_MONTH_DAY_YEAR = re.compile(r"\b([A-Za-z]+)\.?\s+(\d{1,2}),?\s+(\d{4})\b")


class InvoiceDates(BaseModel):
    invoice_date: str | None = Field(description="Invoice issue date, YYYY-MM-DD, or null")
    due_date: str | None = Field(description="Payment due date, YYYY-MM-DD, or null")


def parse_date(text: str) -> date | None:
    """Return the first date found in ``text``."""
    candidates: list[tuple[int, date]] = []
    for pattern, order in _NUMERIC:
        for m in pattern.finditer(text):
            a, b, c = (int(g) for g in m.groups())
            y, mo, d = (a, b, c) if order == "ymd" else (c, b, a)
            try:
                candidates.append((m.start(), date(y, mo, d)))
            except ValueError:
                pass
    for m in _DAY_MONTH_YEAR.finditer(text):
        mo = _MONTHS.get(m.group(2).lower())
        if mo:
            try:
                candidates.append((m.start(), date(int(m.group(3)), mo, int(m.group(1)))))
            except ValueError:
                pass
    for m in _MONTH_DAY_YEAR.finditer(text):
        mo = _MONTHS.get(m.group(1).lower())
        if mo:
            try:
                candidates.append((m.start(), date(int(m.group(3)), mo, int(m.group(2)))))
            except ValueError:
                pass
    return min(candidates)[1] if candidates else None


def _find_labelled(text: str, labels: str) -> str | None:
    pattern = re.compile(rf"(?:{labels})\s*:?\s*(.*)", re.IGNORECASE)
    for line in text.splitlines():
        m = pattern.search(line)
        if m:
            found = parse_date(m.group(1))
            if found:
                return found.isoformat()
    return None


def extract_dates_rules(text: str) -> dict:
    return {
        "invoice_date": _find_labelled(text, INVOICE_LABELS),
        "due_date": _find_labelled(text, DUE_LABELS),
    }


def _normalize_iso(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return datetime.strptime(value.strip(), "%Y-%m-%d").date().isoformat()
    except ValueError:
        parsed = parse_date(value)
        return parsed.isoformat() if parsed else None


def extract_dates(parsed: dict, params: DateParams, rt) -> NodeOutput:
    text = parsed["text"]
    if params.method == "rules":
        return NodeOutput(result=extract_dates_rules(text))
    if params.method != "llm":
        raise ValueError(f"Unknown date extraction method '{params.method}'")

    res = rt.call_llm(
        model=params.model,
        system=load_prompt(params.prompt_id),
        text=text,
        schema=InvoiceDates,
    )
    out = res.output
    return NodeOutput(
        result={
            "invoice_date": _normalize_iso(out.invoice_date),
            "due_date": _normalize_iso(out.due_date),
        },
        input_tokens=res.input_tokens,
        output_tokens=res.output_tokens,
    )
