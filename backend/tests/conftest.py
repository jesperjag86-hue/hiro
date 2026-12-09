from __future__ import annotations

import json
import shutil
import threading
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

import hyperparams
from hyperparams import PipelineConfig
from main import build_graph, invoice_graph
from pipeline import app
from pipeline.cache import Cache
from pipeline.llm import RateLimiter
from pipeline.nodes.parse import parse_pdf
from pipeline.runtime import Runtime


def unlimited(cfg: PipelineConfig) -> PipelineConfig:
    """cfg without the LLM rate limit: the mocked API answers instantly (the limiter has its own test)."""
    return replace(cfg, run=replace(cfg.run, llm_requests_per_minute={}, llm_default_requests_per_minute=0))


def get_config(name: str = "llm") -> PipelineConfig:
    """The configuration in hyperparams.py for tests: local PyMuPDF parsing (tests
    never call LlamaCloud; LlamaParse has a fake in test_llamaparse.py) and no
    LLM rate limit. LLM calls go to the mocked Groq API (``mock_llm``)."""
    if name != "llm":
        raise ValueError(f"unknown test config {name!r}")
    local = hyperparams.ParseParams(engine="pymupdf", ocr=False, result_type=None, tier=None, tier_version=None)
    return unlimited(replace(hyperparams.PipelineConfig(), parse=local))


def run_pipeline(cfg: PipelineConfig, **kwargs) -> dict:
    """Build main.build_graph for cfg and run it."""
    return app.run(build_graph, cfg, **kwargs)


def extracted(handoff: dict) -> dict:
    """The extracted values of a handoff payload."""
    return handoff["values"]


def run_one(pdf: Path, cfg: PipelineConfig, tmp_path: Path) -> dict:
    """Run the per-invoice graph on one PDF and return its handoff payload."""
    graph = invoice_graph(cfg)
    rt = Runtime(cache=Cache(tmp_path / ".cache"), limiter=RateLimiter(0))
    run_dir = tmp_path / ".run" / "r"
    graph.invoke(
        {"pdf_path": str(pdf), "company": pdf.parent.name, "run_dir": str(run_dir)},
        config={"configurable": {"runtime": rt}},
    )
    return json.loads((run_dir / pdf.parent.name / pdf.stem / "handoff.json").read_text())


def invoice_text(pdf: Path) -> str:
    """The text the pipeline's local parser produces for a PDF (what the LLM is sent)."""
    local = hyperparams.ParseParams(engine="pymupdf", ocr=False, result_type=None, tier=None, tier_version=None)
    return parse_pdf(str(pdf), local).result["text"].strip()


class AnswerFileMock:
    """A mocked LLM API that finds which known invoice is in the prompt and replies with
    that invoice's answer file as JSON, like the model would. Everything else in the
    pipeline (the provider's client included) runs for real. ``calls`` holds each
    request: model, contents (the prompt) and the provider's own request."""

    def __init__(self, *data_dirs: Path, delay: float = 0.0):
        self.delay = delay
        self.calls: list[dict] = []
        self._lock = threading.Lock()
        self.answers: list[tuple[str, dict]] = []
        self.add(*data_dirs)

    def add(self, *data_dirs: Path) -> None:
        """Learn the invoices (and answer files) in more folders."""
        for d in data_dirs:
            for pdf in sorted(Path(d).glob("*/*.pdf")):
                if pdf.with_suffix(".json").is_file():
                    self.answers.append((invoice_text(pdf), json.loads(pdf.with_suffix(".json").read_text())))

    @property
    def models_used(self) -> set[str]:
        return {c["model"] for c in self.calls}

    def answer_for(self, model: str, contents: str, request: object) -> dict:
        with self._lock:
            self.calls.append({"model": model, "contents": contents, "request": request})
        if self.delay:
            time.sleep(self.delay)
        matches = [answer for text, answer in self.answers if text and text in contents]
        if not matches:
            raise AssertionError(f"{type(self).__name__}: the prompt contains none of the known invoices")
        return matches[0]


class GeminiAPIMock(AnswerFileMock):
    """Mock for ``google.genai.Client``: ``client.models.generate_content``."""

    def __init__(self, *data_dirs: Path, delay: float = 0.0):
        super().__init__(*data_dirs, delay=delay)
        self.client_class = mock.MagicMock(name="genai.Client")
        self.client_class.return_value.models.generate_content.side_effect = self.generate_content

    def generate_content(self, *, model, contents, config=None):
        answer = self.answer_for(model, contents, config)
        usage = SimpleNamespace(prompt_token_count=100, candidates_token_count=20, thoughts_token_count=0)
        return SimpleNamespace(text=json.dumps(answer), usage_metadata=usage, prompt_feedback=None)


class GroqAPIMock(AnswerFileMock):
    """Mock for Groq's chat completions API: replaces ``pipeline.llm.groq_post``."""

    def post(self, url, body, api_key, timeout):
        assert url.endswith("/openai/v1/chat/completions") and api_key == "test-key"
        answer = self.answer_for(body["model"], body["messages"][-1]["content"], body)
        reply = {"choices": [{"message": {"role": "assistant", "content": json.dumps(answer)}, "finish_reason": "stop"}],
                 "usage": {"prompt_tokens": 100, "completion_tokens": 20}}
        return 200, {}, json.dumps(reply).encode()


@pytest.fixture
def mock_llm(monkeypatch, sample_data):
    """Mock Groq, the provider hyperparams.py uses, for this test: no network, no real key.
    Answers for the 9 sample invoices; call ``mock_llm.add(folder)`` for other invoices."""
    api = GroqAPIMock(sample_data)
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setattr("pipeline.llm.groq_post", api.post)
    return api


@pytest.fixture
def mock_gemini(monkeypatch, sample_data):
    """Mock the Gemini SDK for this test (a step with provider="gemini")."""
    api = GeminiAPIMock(sample_data)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr("google.genai.Client", api.client_class)
    return api


@pytest.fixture(autouse=True)
def no_api_keys(monkeypatch):
    """Tests never reach LlamaCloud, Claude, Gemini or Groq: without keys the real clients refuse to start."""
    for name in ("LLAMA_CLOUD_API_KEY", "ANTHROPIC_API_KEY", "LLAMA_CLOUD_BASE_URL",
                 "GEMINI_API_KEY", "GOOGLE_API_KEY", "GROQ_API_KEY"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]  # the project root (backend/tests/conftest.py)


@pytest.fixture(scope="session")
def sample_data(tmp_path_factory) -> Path:
    """The 9 synthetic sample invoices, generated once per test session
    (.data/ is not in the repository)."""
    from dummy_data import make_all

    data = tmp_path_factory.mktemp("sample_data")
    make_all(data)
    return data


@pytest.fixture
def workdir(tmp_path, sample_data):
    """A copy of the three basic sample invoices plus empty .run and .cache."""
    data = tmp_path / ".data"
    for company in ("acme_ab", "nordic_supply"):
        shutil.copytree(sample_data / company, data / company)
    return {"data": data, "runs": tmp_path / ".run", "cache": tmp_path / ".cache", "root": tmp_path}
