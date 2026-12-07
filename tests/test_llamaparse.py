"""LlamaParse engine (with a fake client: no network, no API key) and .env loading."""

from dataclasses import replace
from types import SimpleNamespace

import pymupdf
import pytest

import hyperparams
from hyperparams import ParseParams
from pipeline.app import load_env
from pipeline.nodes.parse import parse_pdf
from pipeline.runtime import Runtime
from tests.conftest import extracted, get_config, run_pipeline, unlimited


class FakeLlamaParse:
    """Mimics llama_cloud_services.LlamaParse: parse() -> result with
    get_markdown_documents / get_text_documents (one document per page)."""

    def __init__(self):
        self.calls = []

    def __call__(self, **options):
        self.options = options
        return self

    def parse(self, path, extra_info=None):
        self.calls.append(path)
        self.extra_info = extra_info
        opened = pymupdf.open(stream=path, filetype="pdf") if isinstance(path, bytes) else pymupdf.open(path)
        with opened as doc:
            pages = [p.get_text("text", sort=True) for p in doc]
        docs = [SimpleNamespace(text=t) for t in pages]
        return SimpleNamespace(get_markdown_documents=lambda split_by_page: docs,
                               get_text_documents=lambda split_by_page: docs)


def runtime(fake):
    return Runtime(cache=None, limiter=None, llamaparse=fake)


def test_llamaparse_options_come_from_params(repo_root, sample_data):
    fake = FakeLlamaParse()
    pdf = sample_data / "acme_ab" / "invoice_2026_001.pdf"
    out = parse_pdf(str(pdf), ParseParams(engine="llamaparse", ocr=True, result_type="text", language="da"), runtime(fake))
    assert fake.options == {"result_type": "text", "disable_ocr": False, "language": "da",
                            "tier": "fast", "version": "latest"}
    assert out.result["page_count"] == 1 and "Total" in out.result["text"]


def test_llamaparse_needs_result_type(repo_root, sample_data):
    pdf = sample_data / "acme_ab" / "invoice_2026_001.pdf"
    with pytest.raises(ValueError, match="result_type"):
        parse_pdf(str(pdf), ParseParams(engine="llamaparse", result_type=None), runtime(FakeLlamaParse()))


def test_missing_api_key_gives_clear_error(repo_root, monkeypatch, sample_data):
    monkeypatch.delenv("LLAMA_CLOUD_API_KEY", raising=False)
    pdf = sample_data / "acme_ab" / "invoice_2026_001.pdf"
    with pytest.raises(RuntimeError, match="LLAMA_CLOUD_API_KEY"):
        parse_pdf(str(pdf), ParseParams(engine="llamaparse", result_type="markdown"), runtime(None))


def test_llamaparse_config_end_to_end(workdir, mock_gemini):
    fake = FakeLlamaParse()
    cfg = unlimited(hyperparams.PipelineConfig())  # LlamaParse (fake) + Gemini (mocked)
    rec = run_pipeline(cfg, data_dir=workdir["data"], run_root=workdir["runs"],
                       cache_root=workdir["cache"], llamaparse=fake)
    assert rec["summary"]["ok"] == 3 and len(fake.calls) == 3
    assert rec["params_check"] == {"unused": {}, "not_run": []}
    # Cached: a second run sends nothing to LlamaParse or Gemini.
    calls = len(mock_gemini.calls)
    run_pipeline(cfg, data_dir=workdir["data"], run_root=workdir["runs"],
                 cache_root=workdir["cache"], llamaparse=fake)
    assert len(fake.calls) == 3 and len(mock_gemini.calls) == calls


def test_load_env_skips_empty_and_keeps_existing(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("LLAMA_CLOUD_API_KEY=llx-test\nANTHROPIC_API_KEY=\nKEEP_ME=from-file\n")
    monkeypatch.delenv("LLAMA_CLOUD_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("KEEP_ME", "from-shell")
    assert load_env(env) == ["LLAMA_CLOUD_API_KEY"]
    import os
    assert os.environ["LLAMA_CLOUD_API_KEY"] == "llx-test"
    assert "ANTHROPIC_API_KEY" not in os.environ
    assert os.environ["KEEP_ME"] == "from-shell"
    monkeypatch.delenv("LLAMA_CLOUD_API_KEY")
