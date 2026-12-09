"""Line extractor node: parsed text -> who sent the invoice to whom, how to pay it,
and every line on it, via an LLM. Built for insurance premium invoices (one line per
policy: cover, policy number, insured object, period, premium, tax, amount), and
works for other invoices too (their item lines). The next step, check, does the sums.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import BaseModel, Field

from ..params import render_prompt, require_llm_settings
from . import NodeOutput
from .dates import iso_date

if TYPE_CHECKING:
    from hyperparams import LineParams


class InvoiceLine(BaseModel):
    cover: str | None = Field(
        default=None,
        description="Kind of line, in English: building, contents, motor, liability, business_interruption, "
        "cargo, workers_compensation, cyber, travel, health, other_insurance, fee, discount (discounts, credits "
        "and adjustments), or item (a line that is not insurance)",
    )
    description: str | None = Field(default=None, description="The line's text as printed")
    policy_number: str | None = Field(default=None, description="The policy number, or null")
    insured_object: str | None = Field(
        default=None, description="What is insured (address, vehicle and registration, staff, ...), or null")
    period_start: str | None = Field(default=None, description="Start of the period covered, YYYY-MM-DD, or null")
    period_end: str | None = Field(default=None, description="End of the period covered, YYYY-MM-DD, or null")
    premium: float | None = Field(
        default=None, description="The line's amount before tax (premium, fee or discount; negative for credits)")
    tax: float | None = Field(default=None, description="The tax on this line as printed (0 if printed as 0), or null")
    amount: float | None = Field(default=None, description="The line's total as printed")


class InvoiceLines(BaseModel):
    issuer: str | None = Field(default=None, description="Who sent the invoice (the insurer), or null")
    customer: str | None = Field(default=None, description="Who is billed (the policyholder), or null")
    invoice_number: str | None = Field(default=None, description="The invoice number, or null")
    payment_reference: str | None = Field(
        default=None, description="The reference to give when paying (OCR, FIK, payment reference), or null")
    payment_account: str | None = Field(
        default=None, description="Where to pay: bank account, Bankgiro, IBAN, sort code and account, or null")
    lines: list[InvoiceLine] = Field(default_factory=list, description="Every line, in order")
    tax_below_lines: float | None = Field(
        default=None,
        description="VAT or tax added below the lines that is NOT already in the line amounts, or null. "
        "Null when the lines already include their tax.",
    )
    total: float | None = Field(default=None, description="The total to pay, as printed")


def extract_lines(parsed: dict, params: LineParams, rt) -> NodeOutput:
    require_llm_settings(params)
    res = rt.call_llm(
        provider=params.provider,
        model=params.model,
        system=params.system_prompt,
        prompt=render_prompt(params.prompt, parsed["text"]),
        schema=InvoiceLines,
    )
    out = res.output
    lines = []
    for line in out.lines:
        item = line.model_dump()
        item["period_start"], item["period_end"] = iso_date(line.period_start), iso_date(line.period_end)
        lines.append(item)
    return NodeOutput(
        result={
            "issuer": out.issuer,
            "customer": out.customer,
            "invoice_number": out.invoice_number,
            "payment_reference": out.payment_reference,
            "payment_account": out.payment_account,
            "lines": lines,
            # For the check step only (not invoice values): the total as printed on the
            # invoice, and any tax added below the lines.
            "total_due": out.total,
            "tax_below_lines": out.tax_below_lines,
        },
        input_tokens=res.input_tokens,
        output_tokens=res.output_tokens,
    )
