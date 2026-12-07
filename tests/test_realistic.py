"""The six realistic sample invoices extract to exactly the values printed on them."""

import pytest

from tests.conftest import get_config
from pipeline.realistic import sample_specs
from tests.conftest import extracted, run_one


@pytest.mark.parametrize("config_name", ["rules", "llm"])
@pytest.mark.parametrize("spec", sample_specs(), ids=lambda s: s.folder)
def test_realistic_invoice_extracts(spec, config_name, repo_root, tmp_path, fake_llm, sample_data):
    pdf = sample_data / spec.folder / spec.filename
    out = run_one(pdf, get_config(config_name), tmp_path, fake_llm)
    assert out["status"] == "ok"
    assert extracted(out) == spec.expected()
    assert out["warnings"] == []


def test_totals_add_up():
    for s in sample_specs():
        assert s.net + s.vat == s.total
