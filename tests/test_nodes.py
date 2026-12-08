import json

import pytest

from pipeline.nodes.amounts import check_totals
from pipeline.nodes.dates import iso_date
from tests.conftest import extracted, get_config, run_one


def test_sample_invoice_matches_expected(tmp_path, mock_gemini, sample_data):
    expected = json.loads((sample_data / "acme_ab" / "invoice_2026_001.json").read_text())
    out = run_one(sample_data / "acme_ab" / "invoice_2026_001.pdf", get_config(), tmp_path)
    assert out["status"] == "ok"
    assert extracted(out) == expected
    assert out["warnings"] == []


def test_every_sample_matches_its_answer_file(tmp_path, mock_gemini, sample_data):
    """Each sample <name>.pdf has <name>.json with the correct answer."""
    from pipeline.evaluate import EvalSettings, compare

    pdfs = sorted(sample_data.glob("*/*.pdf"))
    assert len(pdfs) == 12
    for pdf in pdfs:
        answer = json.loads(pdf.with_suffix(".json").read_text())
        out = run_one(pdf, get_config(), tmp_path)
        result = compare(answer, extracted(out), EvalSettings())
        assert result["correct"] == result["total"], (pdf.name, result["keys"])


@pytest.mark.parametrize("raw,iso", [
    ("2026-11-03", "2026-11-03"), (" 2026-11-03 ", "2026-11-03"),
    ("03.11.2026", None), ("2026-02-30", None), ("", None), (None, None),
])
def test_llm_dates_must_be_real_iso_dates(raw, iso):
    assert iso_date(raw) == iso


def test_check_totals():
    assert check_totals({"net": 100.0, "vat": 25.0, "total": 125.0}) == []
    assert check_totals({"net": 100.0, "vat": 25.0, "total": 130.0}) == ["net + vat (125.00) != total (130.00)"]
    assert check_totals({"net": 100.0, "vat": None, "total": 125.0}) == ["missing: vat"]


def test_broken_pdf_is_recorded_not_raised(tmp_path):
    bad = tmp_path / "data" / "x_co" / "broken.pdf"
    bad.parent.mkdir(parents=True)
    bad.write_bytes(b"this is not a pdf")
    out = run_one(bad, get_config(), tmp_path)
    assert out["status"] == "failed"
    assert out["nodes"]["parse"]["status"] == "error"
    assert out["nodes"]["dates"]["status"] == "skipped"
    assert out["nodes"]["amounts"]["status"] == "skipped"
