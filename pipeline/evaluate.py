"""Development-only evaluation: compare each invoice's result with its answer
file and score the run. Added to the graph by main.build_graph(evaluate=True)
(CLI runs); the Docker server builds the graph without these nodes.

    evaluate (per invoice, after handoff): reads <name>.json next to the PDF,
        compares every key, writes eval.json into the invoice's run folder.
    score (once per run, after all invoices): accuracy per key and the share
        of invoices with every key right.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from langchain_core.runnables import RunnableConfig

from .cache import atomic_write_json
from .cached import invoice_dir
from .runtime import get_runtime


@dataclass(frozen=True)
class EvalSettings:
    keys: tuple[str, ...] = ("invoice_date", "due_date", "currency", "net", "vat", "total")
    amount_keys: tuple[str, ...] = ("net", "vat", "total")
    amount_tolerance: float = 0.01  # 1543.2 and 1543.20 are the same amount


def is_correct(key: str, expected: Any, got: Any, settings: EvalSettings) -> bool:
    if expected is None or got is None:
        return expected is None and got is None
    if key in settings.amount_keys:
        try:
            return abs(float(expected) - float(got)) <= settings.amount_tolerance
        except (TypeError, ValueError):
            return False
    if key == "currency":
        return str(expected).upper() == str(got).upper()
    return str(expected) == str(got)


def compare(expected: dict[str, Any], got: dict[str, Any], settings: EvalSettings) -> dict[str, Any]:
    """Per key: expected, got, correct; for the keys present in the answer file."""
    keys = [k for k in settings.keys if k in expected]
    per_key = {
        k: {"expected": expected[k], "got": got.get(k), "correct": is_correct(k, expected[k], got.get(k), settings)}
        for k in keys
    }
    return {"keys": per_key, "correct": sum(v["correct"] for v in per_key.values()), "total": len(per_key)}


def evaluate_invoice(state: dict[str, Any], config: RunnableConfig) -> dict[str, Any]:
    """Graph node: compare this invoice's result with <name>.json, if present."""
    settings = EvalSettings()
    rt = get_runtime(config)
    answer_file = Path(state["pdf_path"]).with_suffix(".json")
    result = (state.get("results") or [{}])[-1]
    entry: dict[str, Any] = {"pdf_path": state["pdf_path"], "answer_file": None}
    if answer_file.is_file():
        expected = json.loads(answer_file.read_text(encoding="utf-8"))
        entry.update(answer_file=str(answer_file), **compare(expected, result, settings))
        if rt.persist:
            atomic_write_json(invoice_dir(state) / "eval.json", entry)
    return {"evaluations": [entry]}


def score_run(state: dict[str, Any]) -> dict[str, Any]:
    """Graph node: accuracy per key over all invoices that have an answer file."""
    settings = EvalSettings()
    evaluated = [e for e in state.get("evaluations", []) if e.get("answer_file")]
    per_key = {}
    for key in settings.keys:
        marks = [e["keys"][key]["correct"] for e in evaluated if key in e["keys"]]
        if marks:
            per_key[key] = {"correct": sum(marks), "total": len(marks), "accuracy": round(sum(marks) / len(marks), 4)}
    all_right = sum(1 for e in evaluated if e["correct"] == e["total"])
    return {"score": {
        "invoices": len(state.get("evaluations", [])),
        "with_answer_file": len(evaluated),
        "all_keys_correct": all_right,
        "all_keys_correct_rate": round(all_right / len(evaluated), 4) if evaluated else None,
        "per_key": per_key,
    }}
