"""Invoice pipeline.

    uv run python main.py [--strict]

Hyperparameters live in hyperparams.py. This file wires the graph.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # hyperparams.py is in the project root

from langgraph.graph import END, START, StateGraph

import hyperparams
from pipeline.app import cli
from pipeline.evaluate import evaluate_invoice, score_run
from pipeline.cached import step
from pipeline.graph import InvoiceOutput, InvoiceState, RunState, compile_graph, fan_out, list_pdfs
from pipeline.handoff import handoff
from pipeline.nodes.amounts import extract_amounts
from pipeline.nodes.check import check_lines
from pipeline.nodes.dates import extract_dates
from pipeline.nodes.lines import extract_lines
from pipeline.nodes.parse import parse_pdf


def invoice_graph(cfg, evaluate=False):
    """One PDF: parse -> {dates, amounts, lines -> check} -> handoff [-> evaluate].
    A step reads the output of the step before it; its name is its hyperparameter section."""
    g = StateGraph(InvoiceState, output_schema=InvoiceOutput)
    g.add_node(step("parse", parse_pdf, cfg.parse))
    g.add_node(step("dates", extract_dates, cfg.dates))
    g.add_node(step("amounts", extract_amounts, cfg.amounts))
    g.add_node(step("lines", extract_lines, cfg.lines))  # every line: policy, cover, premium, tax, amount
    g.add_node(step("check", check_lines, cfg.check))  # do the lines add up? (no LLM)
    g.add_node("handoff", handoff)  # to the downstream agent
    g.add_edge(START, "parse")
    g.add_edge("parse", "dates")
    g.add_edge("parse", "amounts")
    g.add_edge("parse", "lines")
    g.add_edge("lines", "check")
    g.add_edge(["dates", "amounts", "check"], "handoff")
    if evaluate:  # development only: compare with the answer file next to the PDF
        g.add_node("evaluate", evaluate_invoice)
        g.add_edge("handoff", "evaluate")
        g.add_edge("evaluate", END)
    else:
        g.add_edge("handoff", END)
    return compile_graph(g, cfg)


def build_graph(cfg, evaluate=False):
    """The whole run: find the PDFs, then one parallel branch per PDF [-> score].
    evaluate=True for development runs (CLI); the Docker server never sets it."""
    g = StateGraph(RunState)
    g.add_node("discover", list_pdfs)
    g.add_node("process_invoice", invoice_graph(cfg, evaluate))
    g.add_edge(START, "discover")
    g.add_conditional_edges("discover", fan_out, ["process_invoice"])
    if evaluate:  # development only: accuracy per key over the whole run
        g.add_node("score", score_run)
        g.add_edge("process_invoice", "score")
        g.add_edge("score", END)
    else:
        g.add_edge("process_invoice", END)
    return g.compile()


def main(argv=None):
    return cli(build_graph, hyperparams, argv)


if __name__ == "__main__":
    raise SystemExit(main())
