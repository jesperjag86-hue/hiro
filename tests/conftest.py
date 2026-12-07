from __future__ import annotations

import json
import shutil
from dataclasses import replace
import threading
import time
from pathlib import Path

import pytest

import hyperparams
from main import build_graph, invoice_graph
from pipeline import app
from pipeline.cache import Cache
from pipeline.llm import LLMResult, RateLimiter
from pipeline.nodes.amounts import InvoiceAmounts, extract_amounts_rules
from pipeline.nodes.dates import InvoiceDates, extract_dates_rules
from hyperparams import PipelineConfig
from pipeline.runtime import Runtime


class FakeLLM:
    """Stands in for Claude: answers with the rule-based extractor after a
    short delay (to simulate network latency) and counts calls."""

    def __init__(self, delay: float = 0.0):
        self.delay = delay
        self.calls = 0
        self._lock = threading.Lock()

    def extract(self, *, model, system, prompt, schema):
        self.last_request = {"model": model, "system": system, "prompt": prompt}
        self.models_used = getattr(self, "models_used", set()) | {model}
        with self._lock:
            self.calls += 1
        if self.delay:
            time.sleep(self.delay)
        if schema is InvoiceDates:
            out = InvoiceDates(**extract_dates_rules(prompt))
        elif schema is InvoiceAmounts:
            out = InvoiceAmounts(**extract_amounts_rules(prompt, "DKK"))
        else:
            raise AssertionError(f"unexpected schema {schema}")
        return LLMResult(output=out, input_tokens=100, output_tokens=20)


def unlimited(cfg: PipelineConfig) -> PipelineConfig:
    """cfg without the LLM rate limit: fakes answer instantly (the limiter has its own test)."""
    return replace(cfg, run=replace(cfg.run, llm_requests_per_minute={}, llm_default_requests_per_minute=0))


def get_config(name: str) -> PipelineConfig:
    """Test variants of the configuration in hyperparams.py, always with local
    PyMuPDF parsing (tests never call LlamaCloud; LlamaParse has a fake in
    test_llamaparse.py) and no LLM rate limit:
    "llm"   = the real extraction settings (Gemini; tests answer with FakeLLM),
    "rules" = regex extraction."""
    local = hyperparams.ParseParams(engine="pymupdf", ocr=False, result_type=None, tier=None, tier_version=None)
    cfg = replace(hyperparams.PipelineConfig(), parse=local)
    if name == "rules":
        off = dict(method="rules", provider=None, model=None, system_prompt=None, prompt=None)
        cfg = replace(cfg, dates=hyperparams.DateParams(**off), amounts=hyperparams.AmountParams(**off))
    elif name != "llm":
        raise ValueError(f"unknown test config {name!r}")
    return unlimited(cfg)


def run_pipeline(cfg: PipelineConfig, **kwargs) -> dict:
    """Build main.build_graph for cfg and run it."""
    return app.run(build_graph, cfg, **kwargs)


def extracted(handoff: dict) -> dict:
    """The extracted invoice fields of a handoff payload."""
    return {k: handoff[k] for k in ("invoice_date", "due_date", "currency", "net", "vat", "total")}


def run_one(pdf: Path, cfg: PipelineConfig, tmp_path: Path, llm=None) -> dict:
    """Run the per-invoice graph on one PDF and return its handoff payload."""
    graph = invoice_graph(cfg)
    rt = Runtime(cache=Cache(tmp_path / ".cache"), limiter=RateLimiter(0), llm=llm)
    run_dir = tmp_path / ".run" / "r"
    graph.invoke(
        {"pdf_path": str(pdf), "company": pdf.parent.name, "run_dir": str(run_dir)},
        config={"configurable": {"runtime": rt}},
    )
    return json.loads((run_dir / pdf.parent.name / pdf.stem / "handoff.json").read_text())


@pytest.fixture(autouse=True)
def no_api_keys(monkeypatch):
    """Tests never reach LlamaCloud or Claude: without keys the real clients refuse to start."""
    for name in ("LLAMA_CLOUD_API_KEY", "ANTHROPIC_API_KEY", "LLAMA_CLOUD_BASE_URL",
                 "GEMINI_API_KEY", "GOOGLE_API_KEY"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


@pytest.fixture(scope="session")
def sample_data(tmp_path_factory) -> Path:
    """The 9 synthetic sample invoices, generated once per test session
    (.data/ is not in the repository)."""
    from pipeline.realistic import make_realistic
    from pipeline.samples import make_samples

    data = tmp_path_factory.mktemp("sample_data")
    make_samples(data)
    make_realistic(data)
    return data


@pytest.fixture
def fake_llm():
    return FakeLLM()


@pytest.fixture
def workdir(tmp_path, sample_data):
    """A copy of the three basic sample invoices plus empty .run and .cache."""
    data = tmp_path / ".data"
    for company in ("acme_ab", "nordic_supply"):
        shutil.copytree(sample_data / company, data / company)
    return {"data": data, "runs": tmp_path / ".run", "cache": tmp_path / ".cache", "root": tmp_path}
