"""Caching, run folders and the run summary (LLM: mocked Gemini SDK)."""

import csv
import json
from dataclasses import replace
from pathlib import Path

from tests.conftest import get_config, run_pipeline


def llm_cfg(**amounts):
    cfg = get_config("llm")
    return replace(cfg, amounts=replace(cfg.amounts, **amounts))


def run(cfg, w):
    return run_pipeline(cfg, data_dir=w["data"], run_root=w["runs"], cache_root=w["cache"])


def test_second_run_is_all_hits_and_no_llm_calls(workdir, mock_gemini):
    first = run(llm_cfg(), workdir)
    assert first["summary"]["cache_misses"] == 15  # 3 invoices x 5 steps
    assert len(mock_gemini.calls) == 9 == first["summary"]["llm_calls"]  # dates, amounts, lines per invoice
    assert first["summary"]["input_tokens"] == 900

    second = run(llm_cfg(), workdir)
    s = second["summary"]
    assert s["cache_hit_rate"] == 1.0 and s["cache_misses"] == 0
    assert s["llm_calls"] == 0 and len(mock_gemini.calls) == 9
    assert s["input_tokens"] == 0


def test_changing_amount_params_reuses_parse_and_dates(workdir, mock_gemini):
    run(llm_cfg(), workdir)
    rec = run(llm_cfg(currency_default="EUR"), workdir)
    for r in rec["results"]:
        assert (r["hits"], r["misses"]) == (4, 1)  # only amounts runs again
    assert rec["summary"]["llm_calls"] == 3


def test_renamed_pdf_still_hits_cache(workdir, mock_gemini):
    run(llm_cfg(), workdir)
    src = workdir["data"] / "acme_ab" / "invoice_2026_001.pdf"
    src.rename(src.with_name("renamed.pdf"))
    rec = run(llm_cfg(), workdir)
    assert rec["summary"]["cache_misses"] == 0


def test_run_folder_record(workdir, mock_gemini):
    rec = run(llm_cfg(), workdir)
    run_dir = workdir["runs"] / rec["run_dir"].split("/")[-1]
    on_disk = json.loads((run_dir / "run.json").read_text())
    assert set(on_disk["hyperparameters"]) == {"parse", "dates", "amounts", "lines", "check"}
    assert all(len(h["hash"]) == 16 for h in on_disk["hyperparameters"].values())
    assert on_disk["started_at"] and on_disk["finished_at"] and "git_commit" in on_disk
    assert on_disk["summary"]["pdfs"] == 3

    inv = run_dir / "acme_ab" / "invoice_2026_001"
    assert sorted(p.name for p in inv.iterdir()) == [
        "1_parse.md", "2_dates.json", "3_amounts.json", "4_lines.json", "5_check.json", "handoff.json", "nodes.json"]
    assert "Invoice date: 2026-11-03" in (inv / "1_parse.md").read_text()
    assert json.loads((inv / "2_dates.json").read_text()) == {"invoice_date": "2026-11-03", "due_date": "2026-12-03"}
    assert json.loads((inv / "3_amounts.json").read_text())["total"] == 15625.0
    nodes = json.loads((inv / "nodes.json").read_text())
    assert [nodes[n]["cache"] for n in ("parse", "dates", "amounts")] == ["miss"] * 3
    cached = json.loads(open(nodes["parse"]["cache_path"]).read())
    assert cached["key"] == nodes["parse"]["key"] and cached["result"]["page_count"] == 1


def test_run_summary_table(workdir, mock_gemini):
    run(llm_cfg(), workdir)
    rec = run(llm_cfg(), workdir)
    run_dir = Path(rec["run_dir"])
    rows = list(csv.DictReader(open(run_dir / "summary.csv")))
    assert [r["pdf"] for r in rows] == [
        "acme_ab/invoice_2026_001.pdf", "acme_ab/invoice_2026_002.pdf", "nordic_supply/invoice_8841.pdf"]
    assert rows[0]["total"] == "15625.0" and rows[0]["status"] == "ok"
    assert rows[0]["cache"] == "parse hit, dates hit, amounts hit, lines hit, check hit"
    md = (run_dir / "summary.md").read_text()
    assert "| acme_ab/invoice_2026_001.pdf | ok | 2026-11-03 |" in md


def test_failed_node_has_no_result_file_but_is_reported(tmp_path):
    data = tmp_path / ".data" / "x_co"
    data.mkdir(parents=True)
    (data / "broken.pdf").write_bytes(b"not a pdf")
    rec = run_pipeline(llm_cfg(), data_dir=tmp_path / ".data", run_root=tmp_path / ".run",
                       cache_root=tmp_path / ".cache")
    inv = Path(rec["run_dir"]) / "x_co" / "broken"
    assert sorted(p.name for p in inv.iterdir()) == ["handoff.json", "nodes.json"]
    nodes = json.loads((inv / "nodes.json").read_text())
    assert nodes["parse"]["status"] == "error" and nodes["dates"]["status"] == "skipped"
    assert "broken.pdf" in (Path(rec["run_dir"]) / "summary.md").read_text()


def test_cache_has_no_temp_files_left(workdir, mock_gemini):
    run(llm_cfg(), workdir)
    assert not [p for p in workdir["cache"].rglob("*") if p.name.endswith(".tmp")]


def test_graph_is_stored_with_each_run(workdir, mock_gemini):
    rec = run(llm_cfg(), workdir)
    run_dir = Path(rec["run_dir"])
    png = (run_dir / "graph.png").read_bytes()
    assert png.startswith(b"\x89PNG") and len(png) > 5000
    mermaid = (run_dir / "graph.mmd").read_text()
    assert "graph TD" in mermaid and "amounts" in mermaid

    graph = json.loads((run_dir / "graph.json").read_text())
    by_name = {n["name"]: n for n in graph["nodes"]}
    assert {"discover", "parse", "dates", "amounts", "handoff"} <= set(by_name)
    assert by_name["amounts"]["params"]["class"] == "AmountParams"
    assert "params" not in by_name["handoff"]
    assert {"source": "discover", "target": "process_invoice:parse", "conditional": True} in graph["edges"]
    assert rec["graph"]["structure_hash"] == graph["structure_hash"]

    # Same wiring, different hyperparameters: same structure hash.
    other = run(llm_cfg(currency_default="EUR"), workdir)
    assert other["graph"]["structure_hash"] == rec["graph"]["structure_hash"]
