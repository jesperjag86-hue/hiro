"""Handoff to the downstream LLM agent.

Each branch builds one ``HandoffPayload``, validates it, writes it to
``handoff.json`` in the run folder and passes it to ``Runtime.downstream``
(if set). ``HandoffPayload`` is the contract: every payload is validated against it.
"""

from __future__ import annotations

from typing import Any, Literal

from langchain_core.runnables import RunnableConfig
from pydantic import BaseModel, ConfigDict, Field

from .cache import atomic_write_json
from .cached import invoice_dir
from .runtime import get_runtime

class NodeStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["ok", "error", "skipped"]
    key: str | None
    cache: Literal["hit", "miss"] | None
    error: str | None = None


def is_empty(value: Any) -> bool:
    return value is None or value == []


class InvoiceValues(BaseModel):
    """The values the pipeline extracts from an invoice. Filled from the step
    results by field name; answer files (<name>.json) use the same names."""

    model_config = ConfigDict(extra="forbid")
    invoice_date: str | None = None
    due_date: str | None = None
    currency: str | None = None
    net: float | None = None
    vat: float | None = None
    total: float | None = None
    # From the lines and check steps (insurance premium invoices). Left out of the
    # payload when not found, so an invoice without lines looks as before.
    issuer: str | None = Field(default=None, exclude_if=is_empty)
    customer: str | None = Field(default=None, exclude_if=is_empty)
    invoice_number: str | None = Field(default=None, exclude_if=is_empty)
    payment_reference: str | None = Field(default=None, exclude_if=is_empty)
    payment_account: str | None = Field(default=None, exclude_if=is_empty)
    lines: list[dict[str, Any]] | None = Field(default=None, exclude_if=is_empty)  # with calculated, line_ok
    lines_total: float | None = Field(default=None, exclude_if=is_empty)  # sum of the line amounts
    difference: float | None = Field(default=None, exclude_if=is_empty)  # invoice total - calculated total
    adds_up: bool | None = Field(default=None, exclude_if=is_empty)  # True: every line and the total add up


class HandoffPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    company: str
    pdf_path: str
    status: Literal["ok", "partial", "failed"]
    values: InvoiceValues
    warnings: list[str]
    nodes: dict[str, NodeStatus]


def step_envelopes(state: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Each step's envelope, in pipeline order (step number)."""
    steps = state.get("steps") or {}
    return dict(sorted(steps.items(), key=lambda item: item[1].get("step", 0)))


def build_payload(state: dict[str, Any]) -> HandoffPayload:
    """One payload from all step results: every result field that InvoiceValues
    defines is taken over by name; warnings from all steps are collected."""
    envelopes = step_envelopes(state)
    results = [e.get("result") or {} for e in envelopes.values()]
    fields = InvoiceValues.model_fields
    values = {k: v for r in results for k, v in r.items() if k in fields}
    warnings = [w for r in results for w in (r.get("warnings") or [])]

    statuses = [e.get("status") for e in envelopes.values()]
    if statuses and all(s == "ok" for s in statuses):
        status = "ok"
    elif not statuses or statuses[0] != "ok":  # the first step (the PDF) failed
        status = "failed"
    else:
        status = "partial"

    return HandoffPayload(
        company=state["company"],
        pdf_path=state["pdf_path"],
        status=status,
        values=InvoiceValues(**values),
        warnings=warnings,
        nodes={
            name: NodeStatus(status=e.get("status", "skipped"), key=e.get("key"),
                             cache=e.get("cache"), error=e.get("error"))
            for name, e in envelopes.items()
        },
    )


def handoff(state: dict[str, Any], config: RunnableConfig) -> dict[str, Any]:
    """Graph node: one validated payload per invoice, written to handoff.json,
    passed to the downstream agent, and summarised in ``results``."""
    rt = get_runtime(config)
    payload = HandoffPayload.model_validate(build_payload(state).model_dump())
    data = payload.model_dump(mode="json")
    if rt.persist:
        atomic_write_json(invoice_dir(state) / "handoff.json", data)

    downstream_error = None
    if rt.downstream is not None:
        try:
            rt.downstream(data)
        except Exception as exc:  # noqa: BLE001 - keep the failure local to this PDF
            downstream_error = f"{type(exc).__name__}: {exc}"

    envelopes = step_envelopes(state)
    steps = node_report(envelopes)
    if rt.persist:
        atomic_write_json(invoice_dir(state) / "nodes.json", steps)
    entry = {
        "values": data["values"],
        "warnings": data["warnings"],
        "cache": {name: e.get("cache") for name, e in envelopes.items()},
        "used_params": {
            name: e.get("used_params") if e.get("status") == "ok" else None
            for name, e in envelopes.items()
        },
        "company": state["company"],
        "pdf_path": state["pdf_path"],
        "status": payload.status if downstream_error is None else "failed",
        "hits": sum(1 for e in envelopes.values() if e.get("cache") == "hit"),
        "misses": sum(1 for e in envelopes.values() if e.get("cache") == "miss"),
        "input_tokens": sum(e.get("input_tokens", 0) for e in envelopes.values()),
        "output_tokens": sum(e.get("output_tokens", 0) for e in envelopes.values()),
        "errors": [f"{name}: {e['error']}" for name, e in envelopes.items() if e.get("status") == "error"]
        + ([f"downstream: {downstream_error}"] if downstream_error else []),
    }
    entry["invoice"] = data
    if not rt.persist:  # nothing on disk: the caller gets everything in the result
        entry["steps"] = steps
    return {"results": [entry]}


def node_report(envelopes: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Per step: status, when it started, cache hit/miss, key, timing, tokens, params read, error."""
    keep = ("status", "started_at", "cache", "key", "seconds", "input_tokens", "output_tokens",
            "used_params", "error", "cache_path")
    return {name: {k: e[k] for k in keep if e.get(k) is not None} for name, e in envelopes.items()}
