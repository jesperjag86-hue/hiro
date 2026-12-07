"""LangGraph wiring.

Outer graph:  START -> discover -(Send per PDF)-> process_invoice -> END
Inner graph:  START -> parse -> {extract_dates, extract_amounts} -> handoff -> END

To add a node (e.g. a supplier or VAT-number extractor): write the function,
add its params dataclass, then one ``add_node`` and its edges below.
"""

from __future__ import annotations

import operator
from pathlib import Path
from typing import Annotated, Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send

from .cached import cached
from .handoff import handoff
from .hyperparams import PipelineConfig
from .nodes.amounts import extract_amounts
from .nodes.dates import extract_dates
from .nodes.parse import parse_pdf


class InvoiceState(TypedDict, total=False):  # one branch = one PDF
    pdf_path: str
    company: str
    run_dir: str
    parsed: dict
    dates: dict
    amounts: dict
    results: Annotated[list[dict], operator.add]


class InvoiceOutput(TypedDict):
    # Only results flow back to the outer graph; returning run_dir etc. from
    # every parallel branch would conflict in the parent state.
    results: Annotated[list[dict], operator.add]


class RunState(TypedDict, total=False):  # the whole run
    data_dir: str
    run_dir: str
    pdfs: list[dict]
    results: Annotated[list[dict], operator.add]  # merged from all branches


def list_pdfs(state: RunState) -> dict[str, Any]:
    """Walk .data/<company>/*.pdf."""
    root = Path(state["data_dir"])
    pdfs = [
        {"pdf_path": str(p), "company": p.parent.name}
        for p in sorted(root.glob("*/*.pdf"))
        if p.is_file()
    ]
    return {"pdfs": pdfs}


def fan_out(state: RunState) -> list[Send]:
    return [Send("process_invoice", {**pdf, "run_dir": state["run_dir"]}) for pdf in state["pdfs"]]


def build_invoice_graph(cfg: PipelineConfig):
    g = StateGraph(InvoiceState, output_schema=InvoiceOutput)
    g.add_node("parse", cached("parse", parse_pdf, cfg.parse, output_field="parsed"))
    g.add_node(
        "extract_dates",
        cached("dates", extract_dates, cfg.dates, output_field="dates", upstream="parsed"),
    )
    g.add_node(
        "extract_amounts",
        cached("amounts", extract_amounts, cfg.amounts, output_field="amounts", upstream="parsed"),
    )
    g.add_node("handoff", handoff)  # to the downstream LLM agent
    g.add_edge(START, "parse")
    g.add_edge("parse", "extract_dates")
    g.add_edge("parse", "extract_amounts")
    g.add_edge(["extract_dates", "extract_amounts"], "handoff")
    g.add_edge("handoff", END)
    return g.compile()


def build_run_graph(cfg: PipelineConfig):
    g = StateGraph(RunState)
    g.add_node("discover", list_pdfs)
    g.add_node("process_invoice", build_invoice_graph(cfg))
    g.add_edge(START, "discover")
    g.add_conditional_edges("discover", fan_out, ["process_invoice"])
    g.add_edge("process_invoice", END)
    return g.compile()
