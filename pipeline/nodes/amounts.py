"""Amount extractor node: parsed text -> currency, net, VAT and total, via an LLM."""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import BaseModel, Field

from ..params import render_prompt, require_llm_settings
from . import NodeOutput

if TYPE_CHECKING:
    from hyperparams import AmountParams


class InvoiceAmounts(BaseModel):
    currency: str | None = Field(description="ISO 4217 code, e.g. DKK, SEK, EUR; null if not stated")
    net: float | None = Field(description="Amount before VAT, or null")
    vat: float | None = Field(description="VAT amount, or null")
    total: float | None = Field(description="Total amount including VAT, or null")


def check_totals(result: dict, tolerance: float = 0.01) -> list[str]:
    """Warnings when an amount is missing or net + VAT does not equal the total."""
    net, vat, total = result.get("net"), result.get("vat"), result.get("total")
    if None in (net, vat, total):
        missing = [k for k in ("net", "vat", "total") if result.get(k) is None]
        return [f"missing: {', '.join(missing)}"]
    if abs(net + vat - total) > tolerance:
        return [f"net + vat ({net + vat:.2f}) != total ({total:.2f})"]
    return []


def extract_amounts(parsed: dict, params: AmountParams, rt) -> NodeOutput:
    require_llm_settings(params)
    res = rt.call_llm(
        provider=params.provider,
        model=params.model,
        system=params.system_prompt,
        prompt=render_prompt(params.prompt, parsed["text"]),
        schema=InvoiceAmounts,
    )
    out = res.output
    default_currency = params.currency_default  # read always: the fallback is part of the setting
    result = {
        "currency": (out.currency or default_currency).upper(),
        "net": out.net,
        "vat": out.vat,
        "total": out.total,
    }
    result["warnings"] = check_totals(result)
    return NodeOutput(result=result, input_tokens=res.input_tokens, output_tokens=res.output_tokens)
