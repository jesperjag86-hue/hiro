"""Development-only evaluation nodes: compare results with the answer files
(LLM: mocked Gemini SDK)."""

import json
from pathlib import Path
from types import SimpleNamespace

from main import build_graph
from pipeline import app
from pipeline.evaluate import EvalSettings, compare
from tests.conftest import get_config


def run(workdir, evaluate=True):
    return app.run(build_graph, get_config(), evaluate=evaluate, data_dir=workdir["data"],
                   run_root=workdir["runs"], cache_root=workdir["cache"])


def test_correct_results_score_full_marks(workdir, mock_gemini):
    rec = run(workdir)
    score = rec["score"]
    assert (score["invoices"], score["with_answer_file"], score["all_keys_correct"]) == (3, 3, 3)
    assert {k: v["correct"] for k, v in score["per_key"].items()} == {
        "invoice_date": 3, "due_date": 3, "currency": 3, "net": 3, "vat": 3, "total": 3}
    run_dir = Path(rec["run_dir"])
    ev = json.loads((run_dir / "acme_ab" / "invoice_2026_001" / "eval.json").read_text())
    assert ev["correct"] == ev["total"] == 6
    assert ev["keys"]["total"] == {"expected": 15625.0, "got": 15625.0, "correct": True}
    md = (run_dir / "summary.md").read_text()
    assert "| correct |" in md and "| 6/6 |" in md and "## Accuracy against the answer files" in md
    assert "| net | 3/3 | 100% |" in md


def test_wrong_answer_file_is_caught(workdir, mock_gemini):
    answer = workdir["data"] / "acme_ab" / "invoice_2026_002.json"
    data = json.loads(answer.read_text())
    data["net"] = 1.0  # the mocked API still answers with the true value
    answer.write_text(json.dumps(data))
    rec = run(workdir)
    assert rec["score"]["per_key"]["net"] == {"correct": 2, "total": 3, "accuracy": 0.6667}
    assert rec["score"]["all_keys_correct"] == 2
    assert "5/6 (wrong: net)" in (Path(rec["run_dir"]) / "summary.md").read_text()


def test_invoices_without_answer_file_are_not_scored(workdir, mock_gemini):
    (workdir["data"] / "nordic_supply" / "invoice_8841.json").unlink()
    score = run(workdir)["score"]
    assert (score["invoices"], score["with_answer_file"]) == (3, 2)
    assert score["per_key"]["total"]["total"] == 2


def test_keys_come_from_the_answer_file():
    s = EvalSettings()
    result = {"invoice_date": "2026-11-03", "total": 15625.0, "currency": "SEK"}
    out = compare({"invoice_date": "2026-11-03", "total": 15625.0, "po_number": "4471"}, result, s)
    assert list(out["keys"]) == ["invoice_date", "total", "po_number"]
    assert out["keys"]["po_number"] == {"expected": "4471", "got": None, "correct": False}  # missing in result
    assert (out["correct"], out["total"], out["not_checked"]) == (2, 3, ["currency"])


def test_compare_rules():
    s = EvalSettings()
    got = {"invoice_date": "2026-11-21", "due_date": None, "currency": "dkk", "net": 1543.2, "vat": 308.649, "total": 1}
    exp = {"invoice_date": "2026-11-21", "due_date": "2026-12-05", "currency": "DKK", "net": 1543.20, "vat": 308.64, "total": 2}
    keys = compare(exp, got, s)["keys"]
    assert {k: v["correct"] for k, v in keys.items()} == {
        "invoice_date": True, "due_date": False, "currency": True, "net": True, "vat": True, "total": False}


def test_evaluation_nodes_only_when_asked(workdir, mock_gemini):
    on = build_graph(get_config(), evaluate=True).get_graph(xray=True).nodes
    off = build_graph(get_config()).get_graph(xray=True).nodes
    assert {"score", "process_invoice:evaluate"} <= set(on)
    assert not {"score", "process_invoice:evaluate"} & set(off)
    rec = run(workdir, evaluate=False)
    assert "score" not in rec and not list(Path(rec["run_dir"]).glob("*/*/eval.json"))


def test_cli_run_evaluates(workdir, mock_gemini, capsys):
    settings = app.AppSettings(env_file=str(workdir["root"] / "no.env"), data_dir=str(workdir["data"]),
                               runs_dir=str(workdir["runs"]), cache_dir=str(workdir["cache"]))
    assert app.cli(build_graph, SimpleNamespace(PipelineConfig=get_config), [], settings) == 0
    assert "Accuracy: all keys right: 3/3 invoices | invoice_date 3/3" in capsys.readouterr().out
