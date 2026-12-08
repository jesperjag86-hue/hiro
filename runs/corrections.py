"""Corrections: an employee fixes a value the pipeline misread, before storing the result.

A correction never changes a read (the reads are kept as they were); it is its own row in
HIRO's database (runs/store.py, table corrections) for one run and one read, and the
values shown and stored are the read's values with the corrections on top. Read again
starts from a new read, so earlier corrections no longer apply to it. Every correction is
kept, with who made it and when, which gives accuracy numbers per field.

A field is a path in the invoice's values: "total", "due_date", or "lines.3.premium"
(line 3, counting from 0). After corrections the lines' sums are worked out again.
"""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass
from datetime import date
from typing import Any


@dataclass(frozen=True)
class CorrectionRules:
    """Which values can be corrected, and of what kind."""

    fields: tuple[str, ...] = (
        "invoice_date", "due_date", "currency", "net", "vat", "total",
        "issuer", "customer", "invoice_number", "payment_reference", "payment_account",
    )
    line_fields: tuple[str, ...] = ("policy_number", "insured_object", "premium", "tax", "amount")
    numbers: tuple[str, ...] = ("net", "vat", "total", "premium", "tax", "amount")
    dates: tuple[str, ...] = ("invoice_date", "due_date")
    tolerance: float = 0.01  # amounts this close are equal (as the check step)


class CorrectionError(ValueError):
    """A correction that cannot be made; the message is shown to the employee."""


def split_field(field: str, rules: CorrectionRules) -> tuple[str, int | None]:
    """'total' -> ('total', None); 'lines.3.premium' -> ('premium', 3). Raises CorrectionError."""
    line = re.fullmatch(r"lines\.(\d+)\.([a-z_]+)", field)
    if line and line.group(2) in rules.line_fields:
        return line.group(2), int(line.group(1))
    if field in rules.fields:
        return field, None
    raise CorrectionError(f"{field} cannot be corrected")


def field_kind(field: str) -> str:
    """For the accuracy numbers: 'lines.3.premium' -> 'lines.premium'."""
    return re.sub(r"^lines\.\d+\.", "lines.", field)


def parse_value(field: str, raw: Any, rules: CorrectionRules) -> Any:
    """The typed value of a correction: a number, a YYYY-MM-DD date, text, or None (empty)."""
    name, _ = split_field(field, rules)
    if raw is None or (isinstance(raw, str) and raw.strip() == ""):
        return None
    if name in rules.numbers:
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            return round(float(raw), 2)
        text = str(raw).strip().replace(" ", "")
        if re.fullmatch(r"-?\d{1,3}(\.\d{3})+,\d+", text) or re.fullmatch(r"-?\d+,\d+", text):
            text = text.replace(".", "").replace(",", ".")  # 1.234,56 -> 1234.56
        text = text.replace(",", "")  # 1,234.56 -> 1234.56
        try:
            return round(float(text), 2)
        except ValueError:
            raise CorrectionError(f"{field}: '{raw}' is not an amount") from None
    if name in rules.dates:
        try:
            return date.fromisoformat(str(raw).strip()).isoformat()
        except ValueError:
            raise CorrectionError(f"{field}: '{raw}' is not a date (YYYY-MM-DD)") from None
    return str(raw).strip()


def _recheck_lines(values: dict[str, Any], original: dict[str, Any], rules: CorrectionRules) -> None:
    """Works the lines' sums out again (as pipeline/nodes/check.py) after a correction."""
    lines = values.get("lines")
    if not isinstance(lines, list) or not lines:
        return
    for line in lines:
        premium, tax, amount = line.get("premium"), line.get("tax"), line.get("amount")
        if isinstance(premium, (int, float)) and isinstance(amount, (int, float)):
            line["calculated"] = round(premium + (tax or 0.0), 2)
            line["line_ok"] = abs(line["calculated"] - amount) <= rules.tolerance
    amounts = [line.get("amount") for line in lines]
    if any(not isinstance(a, (int, float)) for a in amounts):
        return
    # Tax added below the lines (not a value of its own): what the read's difference implies.
    tax_below = 0.0
    if all(isinstance(original.get(k), (int, float)) for k in ("total", "difference", "lines_total")):
        tax_below = round(original["total"] + original["difference"] - original["lines_total"], 2)
    values["lines_total"] = round(sum(amounts), 2)
    total = values.get("total")
    if isinstance(total, (int, float)):
        values["difference"] = round(values["lines_total"] + tax_below - total, 2)
        values["adds_up"] = abs(values["difference"]) <= rules.tolerance and all(
            line.get("line_ok") is not False for line in lines)


def apply_corrections(
    values: dict[str, Any], corrections: list[dict[str, Any]], rules: CorrectionRules
) -> tuple[dict[str, Any], dict[str, Any]]:
    """(the values with the corrections on top, field -> the value the pipeline read).
    Later corrections of the same field win."""
    out = copy.deepcopy(values)
    original: dict[str, Any] = {}
    for correction in corrections:
        field = correction["field"]
        name, line = split_field(field, rules)
        if line is None:
            original.setdefault(field, values.get(name))
            out[name] = correction["new_value"]
        else:
            lines = out.get("lines")
            if not isinstance(lines, list) or line >= len(lines):
                continue  # the read has no such line (corrections of another read)
            original.setdefault(field, (values["lines"][line] or {}).get(name))
            lines[line][name] = correction["new_value"]
    if any(field.startswith("lines.") or field == "total" for field in original):
        _recheck_lines(out, values, rules)
    return out, original
