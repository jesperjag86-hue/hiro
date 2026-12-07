"""Amount extractor node: parsed text -> net, VAT, total and currency."""

from __future__ import annotations

from typing import TYPE_CHECKING

import re
from dataclasses import dataclass

from pydantic import BaseModel, Field

from ..params import render_prompt, require_llm_settings
from . import NodeOutput

if TYPE_CHECKING:
    from hyperparams import AmountParams

@dataclass(frozen=True)
class AmountRules:
    """Labels and patterns used by the rule-based extractor. Changing any of
    them is a code change: bump this node's version in graph.invoice_nodes()."""

    # (field, label pattern), tried in this order at each position: longer,
    # more specific labels first, so "Summa exkl. moms" is net (not "moms" = VAT)
    # and "Total excl. VAT" is net while "Total" is the total.
    labels: tuple[tuple[str, str], ...] = (
        ("net", r"subtotal\s+ekskl\.?(?:\s+moms)?"),
        ("net", r"summa\s+exkl\.?(?:\s+moms)?"),
        ("net", r"sum\s+eks(?:kl)?\.?(?:\s+mva)?"),
        ("net", r"i\s+alt\s+ekskl\.?(?:\s+moms)?"),
        ("net", r"total\s+excl\.?(?:uding)?(?:\s+vat)?"),
        ("net", r"amount\s+excl\.?(?:\s+vat)?"),
        ("net", r"net\s+amount|net\s+total|sub\s*-?total"),
        ("net", r"nettobeløb|nettobeløp|nettobelopp|netto"),
        ("total", r"total\s+incl\.?(?:uding)?(?:\s+vat)?|total\s+due|amount\s+due"),
        ("total", r"summa\s+att\s+betala|att\s+betala|at\s+betale|å\s+betale"),
        ("total", r"totalt|i\s+alt|total"),
        ("vat", r"vat|moms|mva|tax"),
    )
    # A label followed by one of these is a registration number ("VAT no. DK...", "Tax ID").
    id_suffix: str = r"\s*\.?\s*-?\s*(?:no\b|nr\b|number|id\b|reg\b|reg\.)"
    number: str = r"-?\d[\d.,\u00a0 ]*\d|-?\d"
    percent: str = r"\d+(?:[.,]\d+)?\s*%"
    currencies: tuple[str, ...] = ("DKK", "SEK", "NOK", "EUR", "USD", "GBP")
    kroner: tuple[str, ...] = ("DKK", "SEK", "NOK")  # currencies written "kr."
    total_tolerance: float = 0.01


class InvoiceAmounts(BaseModel):
    currency: str | None = Field(description="ISO 4217 code, e.g. DKK, SEK, EUR; null if not stated")
    net: float | None = Field(description="Amount before VAT, or null")
    vat: float | None = Field(description="VAT amount, or null")
    total: float | None = Field(description="Total amount including VAT, or null")


def parse_amount(raw: str) -> float | None:
    """Parse '1.234,56', '1,234.56', '1 234,56', '1250' and similar."""
    s = raw.replace(" ", "").replace(" ", "")
    if not s or not any(c.isdigit() for c in s):
        return None
    has_dot, has_comma = "." in s, "," in s
    if has_dot and has_comma:
        dec = "." if s.rfind(".") > s.rfind(",") else ","
        thousands = "," if dec == "." else "."
        s = s.replace(thousands, "").replace(dec, ".")
    elif has_dot or has_comma:
        sep = "." if has_dot else ","
        parts = s.split(sep)
        if len(parts) > 2 or len(parts[-1]) == 3:
            s = s.replace(sep, "")  # thousands separator(s)
        else:
            s = s.replace(sep, ".")
    try:
        return round(float(s), 2)
    except ValueError:
        return None


def _first_amount(segment: str, rules: AmountRules) -> float | None:
    # Drop percentages such as "VAT 25%" so the rate is not read as the amount.
    cleaned = re.sub(rules.percent, " ", segment)
    match = re.search(rules.number, cleaned)
    return parse_amount(match.group()) if match else None


def detect_currency(text: str, default: str, rules: AmountRules | None = None) -> str:
    rules = rules or AmountRules()
    upper = text.upper()
    for code in rules.currencies:
        if re.search(rf"\b{code}\b", upper):
            return code
    if re.search(r"\bkr\.?(?=\s|\d|$)", text, re.IGNORECASE):
        return default if default in rules.kroner else rules.kroner[0]
    if "€" in text:
        return "EUR"
    return default


def plain_line(line: str) -> str:
    """Strip markdown (e.g. LlamaParse output): table pipes become tabs so a
    row "| Total | 1 250,00 |" reads "Total<TAB>1 250,00"; bold/italic
    markers are removed."""
    line = re.sub(r"\*\*|__", "", line)
    line = re.sub(r"^\s*#+\s*", "", line)  # markdown headings
    return line.replace("|", "\t").strip()


def extract_amounts_rules(text: str, currency_default: str, rules: AmountRules | None = None) -> dict:
    rules = rules or AmountRules()
    found: dict[str, float | None] = {"net": None, "vat": None, "total": None}
    names = [field for field, _ in rules.labels]
    any_label = re.compile(
        "|".join(rf"\b(?P<l{i}>{pattern})\b" for i, (_, pattern) in enumerate(rules.labels)),
        re.IGNORECASE,
    )
    for line in text.splitlines():
        line = plain_line(line)
        hits = [m for m in any_label.finditer(line)
                if not re.match(rules.id_suffix, line[m.end():], re.IGNORECASE)]
        # Each label owns the text up to the next label (several can share a line).
        for m, nxt in zip(hits, hits[1:] + [None]):
            field = names[int(m.lastgroup[1:])]
            if found[field] is None:
                found[field] = _first_amount(line[m.end(): nxt.start() if nxt else len(line)], rules)
    return {"currency": detect_currency(text, currency_default, rules), **found}


def check_totals(result: dict, tolerance: float) -> list[str]:
    net, vat, total = result.get("net"), result.get("vat"), result.get("total")
    warnings = []
    if None in (net, vat, total):
        missing = [k for k in ("net", "vat", "total") if result.get(k) is None]
        warnings.append(f"missing: {', '.join(missing)}")
    elif abs(net + vat - total) > tolerance:
        warnings.append(f"net + vat ({net + vat:.2f}) != total ({total:.2f})")
    return warnings


def extract_amounts(parsed: dict, params: AmountParams, rt, rules: AmountRules | None = None) -> NodeOutput:
    rules = rules or AmountRules()
    text = parsed["text"]
    if params.method == "rules":
        result = extract_amounts_rules(text, params.currency_default, rules)
        tokens = (0, 0)
    elif params.method == "llm":
        require_llm_settings(params)
        res = rt.call_llm(
            provider=params.provider,
            model=params.model,
            system=params.system_prompt,
            prompt=render_prompt(params.prompt, text),
            schema=InvoiceAmounts,
        )
        out = res.output
        default_currency = params.currency_default  # fallback when the invoice states none
        result = {
            "currency": (out.currency or default_currency).upper(),
            "net": out.net,
            "vat": out.vat,
            "total": out.total,
        }
        tokens = (res.input_tokens, res.output_tokens)
    else:
        raise ValueError(f"Unknown amount extraction method '{params.method}'")

    result["warnings"] = check_totals(result, rules.total_tolerance)
    return NodeOutput(result=result, input_tokens=tokens[0], output_tokens=tokens[1])
