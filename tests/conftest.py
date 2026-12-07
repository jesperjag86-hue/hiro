from __future__ import annotations

import shutil
import threading
import time
from pathlib import Path

import pytest

from pipeline.llm import LLMResult
from pipeline.nodes.amounts import InvoiceAmounts, extract_amounts_rules
from pipeline.nodes.dates import InvoiceDates, extract_dates_rules

ROOT = Path(__file__).resolve().parent.parent
SAMPLE_DATA = ROOT / ".data"


class FakeLLM:
    """Stands in for Claude: answers with the rule-based extractor after a
    short delay (to simulate network latency) and counts calls."""

    def __init__(self, delay: float = 0.0):
        self.delay = delay
        self.calls = 0
        self._lock = threading.Lock()

    def extract(self, *, model, system, text, schema):
        with self._lock:
            self.calls += 1
        if self.delay:
            time.sleep(self.delay)
        if schema is InvoiceDates:
            out = InvoiceDates(**extract_dates_rules(text))
        elif schema is InvoiceAmounts:
            out = InvoiceAmounts(**extract_amounts_rules(text, "DKK"))
        else:
            raise AssertionError(f"unexpected schema {schema}")
        return LLMResult(output=out, input_tokens=100, output_tokens=20)


@pytest.fixture
def fake_llm():
    return FakeLLM()


@pytest.fixture
def workdir(tmp_path):
    """A copy of the sample .data folder plus empty .run and .cache."""
    data = tmp_path / ".data"
    shutil.copytree(SAMPLE_DATA, data)
    return {"data": data, "runs": tmp_path / ".run", "cache": tmp_path / ".cache", "root": tmp_path}
