"""Check node: do the lines add up? No LLM: arithmetic on what the lines step read.

Per line:   premium + tax = the line's amount            -> calculated, line_ok
Invoice:    sum of the line amounts (+ any tax added below the lines) = the total printed
            on the invoice, and every line is right       -> lines_total, difference, adds_up

adds_up is True (all right), False (something does not add up: a warning says what),
or None (nothing to check: no lines, or an amount could not be read).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from . import NodeOutput

if TYPE_CHECKING:
    from hyperparams import CheckParams


def check_line(line: dict[str, Any], tolerance: float) -> dict[str, Any]:
    premium, tax, amount = line.get("premium"), line.get("tax"), line.get("amount")
    calculated = None if premium is None else round(premium + (tax or 0.0), 2)
    ok = None if calculated is None or amount is None else abs(calculated - amount) <= tolerance
    return {**line, "calculated": calculated, "line_ok": ok}


def check_lines(extracted: dict, params: CheckParams, rt) -> NodeOutput:
    tolerance = params.tolerance
    lines = [check_line(line, tolerance) for line in extracted.get("lines") or []]
    result: dict[str, Any] = {"lines": lines, "lines_total": None, "difference": None, "adds_up": None,
                              "warnings": []}
    amounts = [line.get("amount") for line in lines]
    if not lines or any(a is None for a in amounts):
        if lines:
            result["warnings"].append("check: a line amount could not be read, so the sums were not checked")
        return NodeOutput(result=result)

    lines_total = round(sum(amounts), 2)
    calculated_total = round(lines_total + (extracted.get("tax_below_lines") or 0.0), 2)
    total_due = extracted.get("total_due")
    wrong_lines = [line for line in lines if line["line_ok"] is False]
    for line in wrong_lines:
        label = line.get("policy_number") or line.get("description") or "a line"
        result["warnings"].append(
            f"check: {label}: premium + tax = {line['calculated']:.2f}, but the line says {line['amount']:.2f}")
    result["lines_total"] = lines_total
    if total_due is None:
        result["warnings"].append("check: the invoice total could not be read, so the lines were not compared with it")
        return NodeOutput(result=result)
    difference = round(total_due - calculated_total, 2)
    if abs(difference) > tolerance:
        result["warnings"].append(
            f"check: the lines add up to {calculated_total:.2f}, but the invoice total is {total_due:.2f} "
            f"(difference {difference:.2f})")
    result["difference"] = difference
    result["adds_up"] = abs(difference) <= tolerance and not wrong_lines
    return NodeOutput(result=result)
