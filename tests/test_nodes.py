import json

import pytest

from tests.conftest import get_config
from pipeline.nodes.amounts import parse_amount
from pipeline.nodes.dates import parse_date
from tests.conftest import extracted, run_one


@pytest.mark.parametrize("config_name", ["rules", "llm"])
def test_sample_invoice_matches_expected(config_name, repo_root, tmp_path, fake_llm, sample_data):
    expected = json.loads((repo_root / "tests" / "expected" / "acme_ab" / "invoice_2026_001.json").read_text())
    pdf = sample_data / "acme_ab" / "invoice_2026_001.pdf"
    out = run_one(pdf, get_config(config_name), tmp_path, fake_llm)
    assert out["status"] == "ok"
    assert extracted(out) == expected
    assert out["warnings"] == []


def test_all_samples_with_rules(repo_root, tmp_path, sample_data):
    want = {
        "invoice_2026_002": ("2026-11-15", "2026-12-15", "SEK", 8000.0, 2000.0, 10000.0),
        "invoice_8841": ("2026-11-21", "2026-12-05", "DKK", 1234.56, 308.64, 1543.2),
    }
    for pdf in (sample_data).glob("*/*.pdf"):
        if pdf.stem in want:
            out = run_one(pdf, get_config("rules"), tmp_path)
            assert tuple(extracted(out).values()) == want[pdf.stem], pdf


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
    out = run_one(bad, get_config("rules"), tmp_path)
    assert out["status"] == "failed"
    assert out["nodes"]["parse"]["status"] == "error"
    assert out["nodes"]["dates"]["status"] == "skipped"
    assert out["nodes"]["amounts"]["status"] == "skipped"
