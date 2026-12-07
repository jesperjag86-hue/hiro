"""The six realistic sample invoices extract to exactly the values printed on them."""

import pytest

from tests.conftest import get_config
from dummy_data.realistic import sample_specs
from tests.conftest import extracted, run_one


@pytest.mark.parametrize("spec", sample_specs(), ids=lambda s: s.folder)
def test_realistic_invoice_extracts(spec, tmp_path, mock_gemini, sample_data):
    out = run_one(sample_data / spec.folder / spec.filename, get_config(), tmp_path)
    assert out["status"] == "ok"
    assert extracted(out) == spec.expected()
    assert out["warnings"] == []


def test_totals_add_up():
    for s in sample_specs():
        assert s.net + s.vat == s.total


def test_answer_files_match_the_specs(sample_data):
    import json
    for s in sample_specs():
        pdf = sample_data / s.folder / s.filename
        assert json.loads(pdf.with_suffix(".json").read_text()) == s.expected()


def test_json_only_keeps_existing_pdfs(tmp_path):
    from dummy_data.realistic import make_realistic
    from dummy_data.basic import make_samples

    make_samples(tmp_path)
    make_realistic(tmp_path)
    pdfs = {p: p.read_bytes() for p in tmp_path.glob("*/*.pdf")}
    for p in tmp_path.glob("*/*.json"):
        p.unlink()
    make_samples(tmp_path, json_only=True)
    make_realistic(tmp_path, json_only=True)
    assert {p: p.read_bytes() for p in tmp_path.glob("*/*.pdf")} == pdfs
    assert len(list(tmp_path.glob("*/*.json"))) == 9
