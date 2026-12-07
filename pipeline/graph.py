"""Graph building blocks: state types, the node registry and the fan-out.

The graphs themselves are wired in ``main.py`` (the application entry point),
which calls ``add_invoice_nodes`` and adds the edges.

To add a node (e.g. a supplier or VAT-number extractor): write the function,
add its frozen params class and a field on PipelineConfig in hyperparams.py,
one NodeSpec in invoice_nodes(), and its edges in main.invoice_graph.
"""

from __future__ import annotations

import operator
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, Callable, TypedDict

from langgraph.graph import StateGraph
from langgraph.types import Send

from .cached import cached
from .handoff import make_handoff
from .params import node_params

if TYPE_CHECKING:
    from hyperparams import PipelineConfig
from .nodes.amounts import extract_amounts
from .nodes.dates import extract_dates
from .nodes.parse import parse_pdf


class InvoiceState(TypedDict, total=False):  # one branch = one PDF
    pdf_path: str  # path on disk, or just the file name when pdf_bytes is given
    pdf_bytes: bytes  # the PDF itself (HTTP uploads: nothing touches the disk)
    company: str
    run_dir: str
    parsed: dict
    dates: dict
    amounts: dict
    results: Annotated[list[dict], operator.add]
    evaluations: Annotated[list[dict], operator.add]  # development runs only


class InvoiceOutput(TypedDict, total=False):
    # Only results (and evaluations) flow back to the outer graph; returning
    # run_dir etc. from every parallel branch would conflict in the parent state.
    results: Annotated[list[dict], operator.add]
    evaluations: Annotated[list[dict], operator.add]


class RunState(TypedDict, total=False):  # the whole run
    data_dir: str
    run_dir: str
    pdfs: list[dict]
    results: Annotated[list[dict], operator.add]  # merged from all branches
    evaluations: Annotated[list[dict], operator.add]  # development runs only
    score: dict  # development runs only: accuracy against the answer files


def list_pdfs(state: RunState) -> dict[str, Any]:
    """Walk .data/<company>/*.pdf, unless the PDFs were passed in directly."""
    if state.get("pdfs"):
        return {}
    root = Path(state["data_dir"])
    pdfs = [
        {"pdf_path": str(p), "company": p.parent.name}
        for p in sorted(root.glob("*/*.pdf"))
        if p.is_file()
    ]
    return {"pdfs": pdfs}


def fan_out(state: RunState) -> list[Send]:
    run_dir = {"run_dir": state["run_dir"]} if state.get("run_dir") else {}
    return [Send("process_invoice", {**pdf, **run_dir}) for pdf in state["pdfs"]]


@dataclass(frozen=True)
class NodeSpec:
    """One hashed, cached node. ``name`` is the PipelineConfig field holding its
    params, the cache folder and the result file name."""

    name: str
    fn: Callable
    output_field: str  # state field the envelope is written to
    upstream: str | None  # state field consumed (None = the PDF itself)
    graph_node: str  # LangGraph node name (must differ from state keys)
    version: str  # code version: bump whenever fn changes (part of the cache key)


def invoice_nodes() -> tuple[NodeSpec, ...]:
    """The hashed, cached nodes of the per-invoice graph."""
    return (
        NodeSpec("parse", parse_pdf, "parsed", None, "parse", version="3"),  # 2: llamaparse, 3: tier
        NodeSpec("dates", extract_dates, "dates", "parsed", "extract_dates", version="2"),  # 2: LLM only
        NodeSpec("amounts", extract_amounts, "amounts", "parsed", "extract_amounts", version="5"),  # 5: LLM only
    )


def node_fields(nodes: tuple[NodeSpec, ...]) -> dict[str, str]:
    """Node name -> state field holding its envelope (used by the handoff)."""
    return {n.name: n.output_field for n in nodes}


def check_config(cfg: PipelineConfig, nodes: tuple[NodeSpec, ...]) -> None:
    """Every params section must belong to a node and every node must have params."""
    sections = set(node_params(cfg))
    names = {n.name for n in nodes}
    problems = [f"params section '{s}' has no node in graph.invoice_nodes()" for s in sorted(sections - names)]
    problems += [f"node '{n}' has no params section in PipelineConfig" for n in sorted(names - sections)]
    if problems:
        raise ValueError("Hyperparameters and nodes do not match: " + "; ".join(problems))


def add_invoice_nodes(g: StateGraph, cfg: PipelineConfig, nodes: tuple[NodeSpec, ...] | None = None) -> None:
    """Add the per-invoice nodes to ``g``: one cached node per NodeSpec
    (parse, extract_dates, extract_amounts), each with its params section from
    cfg, plus "handoff" to the downstream LLM agent."""
    nodes = invoice_nodes() if nodes is None else nodes
    check_config(cfg, nodes)
    for step, spec in enumerate(nodes, start=1):
        g.add_node(
            spec.graph_node,
            cached(spec.name, spec.fn, getattr(cfg, spec.name), version=spec.version, step=step,
                   output_field=spec.output_field, upstream=spec.upstream),
        )
    g.add_node("handoff", make_handoff(node_fields(nodes)))
