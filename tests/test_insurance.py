"""Insurance premium invoices: every policy line extracted, and the check that the
lines add up (premium + tax = amount per line; the lines = the invoice total)."""

import json
from types import SimpleNamespace

import pytest

from dummy_data.insurance import insurance_specs
from hyperparams import CheckParams
from pipeline.evaluate import EvalSettings, compare, is_correct
from pipeline.nodes.check import check_lines
from tests.conftest import extracted, get_config, invoice_text, run_one


def check(lines, total_due, tax_below_lines=None):
    out = check_lines({"lines": lines, "total_due": total_due, "tax_below_lines": tax_below_lines},
                      CheckParams(), SimpleNamespace())
    return out.result


def line(premium, tax, amount, **kw):
    return {"premium": premium, "tax": tax, "amount": amount, **kw}


@pytest.mark.parametrize("spec", insurance_specs(), ids=lambda s: s.folder)
def test_insurance_invoice_extracts_every_policy_and_adds_up(spec, tmp_path, mock_gemini, sample_data):
    out = run_one(sample_data / spec.folder / spec.filename, get_config(), tmp_path)
    values = extracted(out)
    result = compare(spec.expected(), values, EvalSettings())
    assert result["correct"] == result["total"], [k for k, v in result["keys"].items() if not v["correct"]]
    assert values["adds_up"] is True and values["difference"] == 0.0
    assert all(x["line_ok"] for x in values["lines"])
    assert {x["cover"] for x in values["lines"]} >= {"building", "motor", "liability", "fee", "discount"}
    assert out["warnings"] == []


@pytest.mark.parametrize("spec", insurance_specs(), ids=lambda s: s.folder)
def test_the_invoices_add_up_and_print_every_amount(spec, sample_data):
    assert spec.total == spec.premium_total + spec.tax_total
    assert all(x.amount == x.premium + x.tax for x in spec.lines)
    text = invoice_text(sample_data / spec.folder / spec.filename)
    for x in spec.lines:
        assert spec.fmt_money(x.amount) in text and (x.policy_number or x.description) in text
    assert spec.fmt_money(spec.total) in text and spec.payment_reference in text
    answer = json.loads((sample_data / spec.folder / spec.filename).with_suffix(".json").read_text())
    assert answer == spec.expected()


def test_lines_that_add_up():
    r = check([line(100.0, 1.1, 101.1), line(-10.0, -0.11, -10.11), line(45.0, 0.0, 45.0)], 135.99)
    assert (r["adds_up"], r["lines_total"], r["difference"], r["warnings"]) == (True, 135.99, 0.0, [])
    assert [x["calculated"] for x in r["lines"]] == [101.1, -10.11, 45.0]


def test_a_line_whose_premium_and_tax_do_not_make_its_amount():
    r = check([line(100.0, 1.1, 101.1), line(200.0, 2.2, 212.2, policy_number="P-2")], 313.3)
    assert r["adds_up"] is False and [x["line_ok"] for x in r["lines"]] == [True, False]
    assert r["warnings"] == ["check: P-2: premium + tax = 202.20, but the line says 212.20"]


def test_lines_that_do_not_add_up_to_the_total():
    r = check([line(100.0, 0.0, 100.0), line(50.0, 0.0, 50.0)], 160.0)
    assert (r["adds_up"], r["lines_total"], r["difference"]) == (False, 150.0, 10.0)
    assert "the lines add up to 150.00, but the invoice total is 160.00 (difference 10.00)" in r["warnings"][0]


def test_rounding_is_within_the_tolerance():
    assert check([line(33.33, 0.0, 33.33)] * 3, 99.995)["adds_up"] is True


def test_vat_added_below_the_lines_counts_towards_the_total():
    """An ordinary invoice: net item lines, VAT on the subtotal."""
    r = check([line(1000.0, None, 1000.0), line(250.0, None, 250.0)], 1562.5, tax_below_lines=312.5)
    assert r["adds_up"] is True and r["lines_total"] == 1250.0


def test_nothing_to_check():
    assert check([], 100.0)["adds_up"] is None  # no lines: the lamp stays off
    r = check([line(100.0, 0.0, None)], 100.0)
    assert r["adds_up"] is None and "a line amount could not be read" in r["warnings"][0]
    r = check([line(100.0, 0.0, 100.0)], None)
    assert r["adds_up"] is None and r["lines_total"] == 100.0


def test_an_invoice_without_lines_has_no_line_values(tmp_path, mock_gemini, sample_data):
    """The answer files of ordinary invoices have no lines: their values look as before."""
    out = run_one(sample_data / "acme_ab" / "invoice_2026_001.pdf", get_config(), tmp_path)
    assert set(extracted(out)) == {"invoice_date", "due_date", "currency", "net", "vat", "total"}


def test_nested_values_are_compared_key_by_key_and_item_by_item():
    s = EvalSettings()
    assert is_correct({"a": 1.0, "b": "X"}, {"a": 1.004, "b": "x", "extra": 9}, s)
    assert not is_correct({"a": 1.0}, {"a": 2.0}, s)
    assert is_correct([{"a": 1}], [{"a": 1, "line_ok": True}], s)
    assert not is_correct([{"a": 1}], [{"a": 1}, {"a": 2}], s)
    assert is_correct(True, True, s) and not is_correct(True, 1, s) and not is_correct(True, None, s)
