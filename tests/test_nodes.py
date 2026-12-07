import json
from pathlib import Path

import pytest

from pipeline.cache import Cache
from pipeline.graph import build_invoice_graph
from pipeline.hyperparams import AmountParams, DateParams, PipelineConfig
from pipeline.llm import RateLimiter
from pipeline.nodes.amounts import parse_amount
from pipeline.nodes.dates import parse_date
from pipeline.runtime import Runtime

ROOT = Path(__file__).resolve().parent.parent
EXPECTED = ROOT / "tests" / "expected"
FIELDS = ("invoice_date", "due_date", "currency", "net", "vat", "total")


def run_one(pdf: Path, cfg: PipelineConfig, tmp_path: Path, llm=None) -> dict:
    graph = build_invoice_graph(cfg)
    rt = Runtime(cache=Cache(tmp_path / ".cache"), limiter=RateLimiter(0), llm=llm)
    run_dir = tmp_path / ".run" / "r"
    graph.invoke(
        {"pdf_path": str(pdf), "company": pdf.parent.name, "run_dir": str(run_dir)},
        config={"configurable": {"runtime": rt}},
    )
    return json.loads((run_dir / pdf.parent.name / pdf.stem / "handoff.json").read_text())


def rules_cfg():
    return PipelineConfig(dates=DateParams(method="rules"), amounts=AmountParams(method="rules"))


def llm_cfg():
    return PipelineConfig(dates=DateParams(method="llm"), amounts=AmountParams(method="llm"))


@pytest.mark.parametrize("make_cfg", [rules_cfg, llm_cfg], ids=["rules", "fake-llm"])
def test_sample_invoice_matches_expected(make_cfg, tmp_path, fake_llm):
    expected = json.loads((EXPECTED / "acme_ab" / "invoice_2026_001.json").read_text())
    out = run_one(ROOT / ".data" / "acme_ab" / "invoice_2026_001.pdf", make_cfg(), tmp_path, fake_llm)
    assert out["status"] == "ok"
    assert {k: out[k] for k in FIELDS} == expected
    assert out["warnings"] == []


def test_all_samples_with_rules(tmp_path):
    want = {
        "invoice_2026_002": ("2026-11-15", "2026-12-15", "SEK", 8000.0, 2000.0, 10000.0),
        "invoice_8841": ("2026-11-21", "2026-12-05", "DKK", 1234.56, 308.64, 1543.2),
    }
    for pdf in (ROOT / ".data").glob("*/*.pdf"):
        if pdf.stem in want:
            out = run_one(pdf, rules_cfg(), tmp_path)
            assert tuple(out[k] for k in FIELDS) == want[pdf.stem], pdf


@pytest.mark.parametrize(
    "raw,value",
    [("1.234,56", 1234.56), ("1,234.56", 1234.56), ("12 500,00", 12500.0), ("1250", 1250.0),
     ("308,64", 308.64), ("1.250", 1250.0), ("1,250", 1250.0), ("99.5", 99.5)],
)
def test_parse_amount(raw, value):
    assert parse_amount(raw) == value


@pytest.mark.parametrize(
    "raw,iso",
    [("2026-11-03", "2026-11-03"), ("03.11.2026", "2026-11-03"), ("3/11/2026", "2026-11-03"),
     ("3 November 2026", "2026-11-03"), ("November 3, 2026", "2026-11-03"), ("21-11-2026", "2026-11-21")],
)
def test_parse_date(raw, iso):
    assert parse_date(raw).isoformat() == iso


def test_broken_pdf_is_recorded_not_raised(tmp_path):
    bad = tmp_path / "data" / "x_co" / "broken.pdf"
    bad.parent.mkdir(parents=True)
    bad.write_bytes(b"this is not a pdf")
    out = run_one(bad, rules_cfg(), tmp_path)
    assert out["status"] == "failed"
    assert out["nodes"]["parse"]["status"] == "error"
    assert out["nodes"]["dates"]["status"] == "skipped"
    assert out["nodes"]["amounts"]["status"] == "skipped"
