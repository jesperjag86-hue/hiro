"""Amount extractor node: parsed text -> net, VAT, total and currency."""

from __future__ import annotations

import re

from pydantic import BaseModel, Field

from ..hyperparams import AmountParams
from ..runtime import load_prompt
from . import NodeOutput

# Order matters: more specific labels first, so "Total excl. VAT" is net and
# "Subtotal" is not mistaken for the total.
_LABELS: list[tuple[str, str]] = [
    ("net", r"sub\s*-?total|net\s+amount|net\s+total|total\s+excl\.?(?:uding)?(?:\s+vat)?|amount\s+excl\.?(?:\s+vat)?|i\s+alt\s+ekskl\.?(?:\s+moms)?|subtotal\s+ekskl\.?|nettobeløb|netto(?:belopp)?"),
    ("vat", r"vat|moms|mva|tax"),
    ("total", r"total\s+incl\.?(?:uding)?(?:\s+vat)?|total\s+due|amount\s+due|total|i\s+alt|at\s+betale|att\s+betala|totalt"),
]
_LABEL_RES = [(field, re.compile(rf"^\s*(?:{pat})\b", re.IGNORECASE)) for field, pat in _LABELS]
# Registration numbers, not amounts: "VAT no. DK12345678", "Tax ID ...".
_ID_LINE = re.compile(r"^\s*(?:vat|moms|mva|tax)\s*(?:-?\s*)(?:no\b|nr\b|number|id\b|reg)", re.IGNORECASE)
_NUMBER = re.compile(r"-?\d[\d.,  ]*\d|-?\d")
_CURRENCIES = ("DKK", "SEK", "NOK", "EUR", "USD", "GBP")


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


def _last_amount(line: str) -> float | None:
    # Drop percentages such as "VAT 25%" so the rate is not read as the amount.
    cleaned = re.sub(r"\d+(?:[.,]\d+)?\s*%", " ", line)
    matches = _NUMBER.findall(cleaned)
    return parse_amount(matches[-1]) if matches else None


def detect_currency(text: str, default: str) -> str:
    upper = text.upper()
    for code in _CURRENCIES:
        if re.search(rf"\b{code}\b", upper):
            return code
    if re.search(r"\bkr\.?(?=\s|\d|$)", text, re.IGNORECASE):
        return default if default in ("DKK", "SEK", "NOK") else "DKK"
    if "€" in text:
        return "EUR"
    return default


def extract_amounts_rules(text: str, currency_default: str) -> dict:
    found: dict[str, float | None] = {"net": None, "vat": None, "total": None}
    for line in text.splitlines():
        if _ID_LINE.search(line):
            continue
        for field, pattern in _LABEL_RES:
            if pattern.search(line):
                if found[field] is None:
                    found[field] = _last_amount(line)
                break
    return {"currency": detect_currency(text, currency_default), **found}


def check_totals(result: dict) -> list[str]:
    net, vat, total = result.get("net"), result.get("vat"), result.get("total")
    warnings = []
    if None in (net, vat, total):
        missing = [k for k in ("net", "vat", "total") if result.get(k) is None]
        warnings.append(f"missing: {', '.join(missing)}")
    elif abs(net + vat - total) > 0.01:
        warnings.append(f"net + vat ({net + vat:.2f}) != total ({total:.2f})")
    return warnings


def extract_amounts(parsed: dict, params: AmountParams, rt) -> NodeOutput:
    text = parsed["text"]
    if params.method == "rules":
        result = extract_amounts_rules(text, params.currency_default)
        tokens = (0, 0)
    elif params.method == "llm":
        res = rt.call_llm(
            model=params.model,
            system=load_prompt(params.prompt_id),
            text=text,
            schema=InvoiceAmounts,
        )
        out = res.output
        result = {
            "currency": (out.currency or params.currency_default).upper(),
            "net": out.net,
            "vat": out.vat,
            "total": out.total,
        }
        tokens = (res.input_tokens, res.output_tokens)
    else:
        raise ValueError(f"Unknown amount extraction method '{params.method}'")

    result["warnings"] = check_totals(result)
    return NodeOutput(result=result, input_tokens=tokens[0], output_tokens=tokens[1])
