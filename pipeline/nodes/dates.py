"""Date extractor node: parsed text -> invoice date and due date (ISO 8601), via an LLM."""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

from pydantic import BaseModel, Field

from ..params import render_prompt, require_llm_settings
from . import NodeOutput

if TYPE_CHECKING:
    from hyperparams import DateParams


class InvoiceDates(BaseModel):
    invoice_date: str | None = Field(description="Invoice issue date, YYYY-MM-DD, or null")
    due_date: str | None = Field(description="Payment due date, YYYY-MM-DD, or null")


def iso_date(value: str | None) -> str | None:
    """The value if it is a real YYYY-MM-DD date, else None."""
    if not value:
        return None
    try:
        return date.fromisoformat(value.strip()).isoformat()
    except ValueError:
        return None


def extract_dates(parsed: dict, params: DateParams, rt) -> NodeOutput:
    require_llm_settings(params)
    res = rt.call_llm(
        provider=params.provider,
        model=params.model,
        system=params.system_prompt,
        prompt=render_prompt(params.prompt, parsed["text"]),
        schema=InvoiceDates,
    )
    out = res.output
    return NodeOutput(
        result={"invoice_date": iso_date(out.invoice_date), "due_date": iso_date(out.due_date)},
        input_tokens=res.input_tokens,
        output_tokens=res.output_tokens,
    )
