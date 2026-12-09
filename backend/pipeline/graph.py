"""Graph building blocks: state types, discovery, the fan-out, and
``compile_graph`` which connects the steps.

The graphs are wired in ``main.py``: it adds each step with
``step(name, fn, cfg.<name>)`` plus the edges. Nothing else describes a step:
``compile_graph`` takes each step's input from the graph (the output of the
step before it; START = the PDF) and its number from its position, and checks
that every hyperparameter section in PipelineConfig has a step of that name.

To add a step (e.g. a supplier extractor): write its function in
pipeline/nodes/, add its frozen params class and a field on PipelineConfig in
hyperparams.py, and add it plus its edges in main.invoice_graph.
"""

from __future__ import annotations

import operator
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, TypedDict

from langgraph.graph import START, StateGraph
from langgraph.types import Send

from .cached import Step
from .params import node_params

if TYPE_CHECKING:
    from hyperparams import PipelineConfig


def merge(left: dict | None, right: dict | None) -> dict:
    """Reducer: steps running in parallel each add their own entry."""
    return {**(left or {}), **(right or {})}


class InvoiceState(TypedDict, total=False):  # one branch = one PDF
    pdf_path: str  # path on disk, or just the file name when pdf_bytes is given
    pdf_bytes: bytes  # the PDF itself (HTTP uploads: nothing touches the disk)
    company: str
    run_dir: str
    steps: Annotated[dict[str, dict], merge]  # step name -> its envelope (see pipeline/cached.py)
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


def steps_in(g: StateGraph) -> list[Step]:
    """The cached steps added to ``g``, in the order they were added."""
    found = [spec.runnable.func for spec in g.nodes.values()]
    return [f for f in found if isinstance(f, Step)]


def connect_steps(g: StateGraph, cfg: PipelineConfig) -> list[Step]:
    """Fill in each step's input and number from the graph, and check that the
    steps and the hyperparameter sections match."""
    steps = steps_in(g)
    names = {s.name for s in steps}
    sections = set(node_params(cfg))
    problems = [f"hyperparameter section '{s}' has no step of that name in the graph" for s in sorted(sections - names)]
    problems += [f"step '{n}' has no hyperparameter section in PipelineConfig" for n in sorted(names - sections)]
    if problems:
        raise ValueError("Hyperparameters and steps do not match: " + "; ".join(problems))

    for number, s in enumerate(steps, start=1):
        sources = [src for src, dst in g.edges if dst == s.name]
        sources += [src for srcs, dst in g.waiting_edges if dst == s.name for src in srcs]
        upstream = [src for src in sources if src in names]
        if len(upstream) > 1:
            raise ValueError(f"step '{s.name}' has more than one input step: {sorted(upstream)}")
        if not upstream and sources != [START]:
            raise ValueError(f"step '{s.name}' must follow START or exactly one other step")
        s.upstream = upstream[0] if upstream else None
        s.number = number
    return steps


def compile_graph(g: StateGraph, cfg: PipelineConfig):
    """Connect the steps (see ``connect_steps``) and compile."""
    connect_steps(g, cfg)
    return g.compile()
