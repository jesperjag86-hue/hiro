"""Invoice pipeline.

    uv run python main.py [--strict]

Hyperparameters live in hyperparams.py. This file wires the graph.
"""

from langgraph.graph import END, START, StateGraph

import hyperparams
from pipeline.app import cli
from pipeline.graph import InvoiceOutput, InvoiceState, RunState, add_invoice_nodes, fan_out, list_pdfs


def invoice_graph(cfg):
    """One PDF: parse -> {extract_dates, extract_amounts} -> handoff."""
    g = StateGraph(InvoiceState, output_schema=InvoiceOutput)
    add_invoice_nodes(g, cfg)
    g.add_edge(START, "parse")
    g.add_edge("parse", "extract_dates")
    g.add_edge("parse", "extract_amounts")
    g.add_edge(["extract_dates", "extract_amounts"], "handoff")
    g.add_edge("handoff", END)
    return g.compile()


def build_graph(cfg):
    """The whole run: find the PDFs, then one parallel branch per PDF."""
    g = StateGraph(RunState)
    g.add_node("discover", list_pdfs)
    g.add_node("process_invoice", invoice_graph(cfg))
    g.add_edge(START, "discover")
    g.add_conditional_edges("discover", fan_out, ["process_invoice"])
    g.add_edge("process_invoice", END)
    return g.compile()


def main(argv=None):
    return cli(build_graph, hyperparams, argv)


if __name__ == "__main__":
    raise SystemExit(main())
