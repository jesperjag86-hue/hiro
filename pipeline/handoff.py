"""Handoff to the downstream LLM agent.

Each branch builds one ``HandoffPayload``, validates it, writes it to
``handoff.json`` in the run folder and passes it to ``Runtime.downstream``
(if set). The JSON Schema lives in ``schemas/handoff.schema.json``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Literal

from langchain_core.runnables import RunnableConfig
from pydantic import BaseModel, ConfigDict

from .cache import atomic_write_json
from .cached import invoice_dir
from .runtime import get_runtime

class NodeStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["ok", "error", "skipped"]
    key: str | None
    cache: Literal["hit", "miss"] | None
    error: str | None = None


class HandoffPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1"] = "1"  # bump with any change to this model
    company: str
    pdf_path: str
    status: Literal["ok", "partial", "failed"]
    invoice_date: str | None
    due_date: str | None
    currency: str | None
    net: float | None
    vat: float | None
    total: float | None
    warnings: list[str]
    nodes: dict[str, NodeStatus]


def handoff_json_schema() -> dict[str, Any]:
    return HandoffPayload.model_json_schema()


def write_schema(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(handoff_json_schema(), indent=2) + "\n", encoding="utf-8")


def build_payload(state: dict[str, Any], node_fields: dict[str, str]) -> HandoffPayload:
    """``node_fields`` maps node name -> state field holding its envelope."""
    envelopes = {node: state.get(field) or {} for node, field in node_fields.items()}
    dates = envelopes["dates"].get("result") or {}
    amounts = envelopes["amounts"].get("result") or {}

    statuses = [e.get("status") for e in envelopes.values()]
    if all(s == "ok" for s in statuses):
        status = "ok"
    elif envelopes["parse"].get("status") != "ok":
        status = "failed"
    else:
        status = "partial"

    return HandoffPayload(
        company=state["company"],
        pdf_path=state["pdf_path"],
        status=status,
        invoice_date=dates.get("invoice_date"),
        due_date=dates.get("due_date"),
        currency=amounts.get("currency"),
        net=amounts.get("net"),
        vat=amounts.get("vat"),
        total=amounts.get("total"),
        warnings=list(amounts.get("warnings") or []),
        nodes={
            node: NodeStatus(
                status=e.get("status", "skipped"),
                key=e.get("key"),
                cache=e.get("cache"),
                error=e.get("error"),
            )
            for node, e in envelopes.items()
        },
    )


def make_handoff(node_fields: dict[str, str]) -> Callable[[dict[str, Any], RunnableConfig], dict[str, Any]]:
    """Build the handoff node for the given node name -> state field mapping."""

    def handoff(state: dict[str, Any], config: RunnableConfig) -> dict[str, Any]:
        return _handoff(state, config, node_fields)

    return handoff


def _handoff(state: dict[str, Any], config: RunnableConfig, node_fields: dict[str, str]) -> dict[str, Any]:
    rt = get_runtime(config)
    payload = HandoffPayload.model_validate(build_payload(state, node_fields).model_dump())
    data = payload.model_dump(mode="json")
    if rt.persist:
        atomic_write_json(invoice_dir(state) / "handoff.json", data)

    downstream_error = None
    if rt.downstream is not None:
        try:
            rt.downstream(data)
        except Exception as exc:  # noqa: BLE001 - keep the failure local to this PDF
            downstream_error = f"{type(exc).__name__}: {exc}"

    envelopes = [state.get(f) or {} for f in node_fields.values()]
    steps = node_report(node_fields, envelopes)
    if rt.persist:
        atomic_write_json(invoice_dir(state) / "nodes.json", steps)
    entry = {
        **{k: data[k] for k in ("invoice_date", "due_date", "currency", "net", "vat", "total", "warnings")},
        "cache": {node: e.get("cache") for node, e in zip(node_fields, envelopes)},
        "used_params": {
            node: e.get("used_params") if e.get("status") == "ok" else None
            for node, e in zip(node_fields, envelopes)
        },
        "company": state["company"],
        "pdf_path": state["pdf_path"],
        "status": payload.status if downstream_error is None else "failed",
        "hits": sum(1 for e in envelopes if e.get("cache") == "hit"),
        "misses": sum(1 for e in envelopes if e.get("cache") == "miss"),
        "input_tokens": sum(e.get("input_tokens", 0) for e in envelopes),
        "output_tokens": sum(e.get("output_tokens", 0) for e in envelopes),
        "errors": [
            f"{node}: {e['error']}"
            for node, e in zip(node_fields, envelopes)
            if e.get("status") == "error"
        ]
        + ([f"downstream: {downstream_error}"] if downstream_error else []),
    }
    if not rt.persist:  # nothing on disk: the caller gets everything in the result
        entry["invoice"], entry["steps"] = data, steps
    return {"results": [entry]}


def node_report(node_fields: dict[str, str], envelopes: list[dict[str, Any]]) -> dict[str, Any]:
    """Per node: status, cache hit/miss, key, timing, tokens, params read, error."""
    keep = ("status", "cache", "key", "seconds", "input_tokens", "output_tokens",
            "used_params", "error", "cache_path")
    return {
        node: {k: e[k] for k in keep if e.get(k) is not None}
        for node, e in zip(node_fields, envelopes)
    }
