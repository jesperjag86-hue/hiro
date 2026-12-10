"""Every check on the run page can be found in the code: its file and function exist, and
each check result says where it was calculated (invoices/checks/__init__.py, CHECKS)."""

import importlib
from pathlib import Path

from invoices.checks import CHECKS, labelled

PROJECT = Path(__file__).resolve().parents[3]  # the project root (backend/tests/invoices/)


def test_each_check_names_a_file_and_function_that_exist():
    for c in CHECKS:
        path, function = c.source.split(" · ")
        assert (PROJECT / path).is_file(), c
        module = importlib.import_module("invoices.checks." + Path(path).stem)
        assert callable(getattr(module, function)), c
        assert (module.KEY, module.LABEL) == (c.key, c.label), c


def test_the_page_order_and_labels():
    assert [(c.key, c.label) for c in CHECKS] == [
        ("duplicate", "Duplicate"), ("payment", "Payment account"), ("policy", "Policy in HIPPO"),
        ("tax", "Tax"), ("commission", "Commission"), ("policies", "Policies since last year"),
        ("due", "Payment date")]


def test_each_check_result_carries_its_label_and_source():
    out = labelled({"status": "bad", "policy": {"status": "bad", "note": "2 lines differ"}})
    assert out["status"] == "bad"
    assert out["policy"]["label"] == "Policy in HIPPO"
    assert out["policy"]["source"] == "backend/invoices/checks/policy.py · check_policy"
