"""Gemini as an LLM provider (fake Google client: no network, no API key)."""

from types import SimpleNamespace

import pytest

import hyperparams
from pipeline.llm import GeminiLLM, LLMError
from pipeline.nodes.amounts import InvoiceAmounts
from pipeline.nodes.dates import InvoiceDates
from pipeline.runtime import Runtime
from tests.conftest import FakeLLM, extracted, get_config, run_pipeline


class FakeModels:
    def __init__(self, text, usage=None, feedback=None):
        self.text, self.usage, self.feedback = text, usage, feedback
        self.kwargs = None

    def generate_content(self, **kwargs):
        self.kwargs = kwargs
        return SimpleNamespace(text=self.text, usage_metadata=self.usage, prompt_feedback=self.feedback)


def gemini_with(text, **kw):
    models = FakeModels(text, **kw)
    return GeminiLLM(SimpleNamespace(models=models)), models


def test_request_uses_system_prompt_and_json_schema():
    usage = SimpleNamespace(prompt_token_count=120, candidates_token_count=15, thoughts_token_count=5)
    llm, models = gemini_with('{"invoice_date": "2026-11-03", "due_date": null}', usage=usage)
    res = llm.extract(model="gemini-3.5-flash-lite", system="sys", prompt="<invoice>x</invoice>", schema=InvoiceDates)
    assert res.output == InvoiceDates(invoice_date="2026-11-03", due_date=None)
    assert (res.input_tokens, res.output_tokens) == (120, 20)  # thinking tokens count as output
    kw = models.kwargs
    assert kw["model"] == "gemini-3.5-flash-lite" and kw["contents"] == "<invoice>x</invoice>"
    cfg = kw["config"]
    assert cfg.system_instruction == "sys" and cfg.response_mime_type == "application/json"
    assert cfg.response_json_schema == InvoiceDates.model_json_schema()


@pytest.mark.parametrize("text", ["", None, '{"currency": "SEK"}', "not json"])
def test_unusable_output_raises(text):
    llm, _ = gemini_with(text, feedback=SimpleNamespace(block_reason="SAFETY"))
    with pytest.raises(LLMError):
        llm.extract(model="m", system="s", prompt="p", schema=InvoiceAmounts)


def test_runtime_picks_client_by_provider():
    made = []
    factories = {"anthropic": lambda: made.append("anthropic") or "claude-client",
                 "gemini": lambda: made.append("gemini") or "gemini-client"}
    rt = Runtime(cache=None, limiter=None, llm_factories=factories)
    assert rt.client_for("gemini") == "gemini-client" and rt.client_for("gemini") == "gemini-client"
    assert rt.client_for("anthropic") == "claude-client"
    assert made == ["gemini", "anthropic"]  # one client per provider, created on first use
    with pytest.raises(ValueError, match="Unknown LLM provider 'openai'"):
        rt.client_for("openai")


def test_gemini_config_end_to_end(workdir):
    fake = FakeLLM()
    rec = run_pipeline(get_config("llm"), data_dir=workdir["data"], run_root=workdir["runs"],
                       cache_root=workdir["cache"], llm=fake)
    assert rec["summary"]["ok"] == 3
    assert fake.models_used == {"gemma-4-31b-it", "gemini-3.5-flash-lite"}
    assert rec["params_check"] == {"unused": {}, "not_run": []}


def test_provider_is_part_of_the_cache_key(workdir):
    run_pipeline(get_config("llm"), data_dir=workdir["data"], run_root=workdir["runs"],
                 cache_root=workdir["cache"], llm=FakeLLM())
    cfg = get_config("llm")
    from dataclasses import replace
    switched = replace(cfg, dates=replace(cfg.dates, provider="anthropic", model="claude-haiku-5-5"))
    rec = run_pipeline(switched, data_dir=workdir["data"], run_root=workdir["runs"],
                       cache_root=workdir["cache"], llm=FakeLLM())
    assert all(r["cache"] == {"parse": "hit", "dates": "miss", "amounts": "hit"} for r in rec["results"])


def test_missing_gemini_key_fails_per_pdf_not_the_run(workdir):
    rec = run_pipeline(get_config("llm"), data_dir=workdir["data"], run_root=workdir["runs"],
                       cache_root=workdir["cache"])
    assert rec["summary"]["partial"] == 3 and rec["summary"]["failed"] == 0
    assert "GEMINI_API_KEY is not set" in rec["results"][0]["errors"][0]


def test_rules_variant_has_no_provider():
    cfg = get_config("rules")
    assert cfg.dates.provider is None and cfg.amounts.provider is None


def test_each_llm_step_has_its_own_free_tier_model():
    cfg = hyperparams.PipelineConfig()
    assert (cfg.dates.method, cfg.dates.provider, cfg.dates.model) == ("llm", "gemini", "gemma-4-31b-it")
    assert (cfg.amounts.method, cfg.amounts.provider, cfg.amounts.model) == ("llm", "gemini", "gemini-3.5-flash-lite")
    limits = cfg.run.llm_requests_per_minute
    assert cfg.dates.model in limits and cfg.amounts.model in limits


def test_gemini_client_retries_rate_limits(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    llm = GeminiLLM(retries=4)
    retry = llm.client._api_client._http_options.retry_options
    assert retry.attempts == 5 and retry.max_delay == 60.0


def test_server_shares_the_rate_limits_across_requests():
    from main import build_graph
    from pipeline.app import AppSettings
    from pipeline.llm import ModelRateLimits
    from pipeline.server import create_app

    seen = []
    import pipeline.server as server
    original = server.run_in_memory
    server.run_in_memory = lambda *a, **kw: seen.append(kw["limiter"]) or original(*a, **kw)
    try:
        from fastapi.testclient import TestClient
        from pathlib import Path
        c = TestClient(create_app(build_graph, get_config("rules"), AppSettings()))
        pdf = (Path(__file__).resolve().parent.parent / ".data" / "acme_ab" / "invoice_2026_001.pdf").read_bytes()
        for _ in range(2):
            c.post("/invoices", content=pdf, headers={"content-type": "application/pdf"})
    finally:
        server.run_in_memory = original
    assert len(seen) == 2 and seen[0] is seen[1] and isinstance(seen[0], ModelRateLimits)


def test_gemma_gets_one_message_with_system_prompt_and_schema():
    reply = 'Here you go:\n```json\n{"invoice_date": "2026-11-03", "due_date": "2026-12-03"}\n```'
    llm, models = gemini_with(reply)
    res = llm.extract(model="gemma-4-31b-it", system="SYSTEM", prompt="<invoice>x</invoice>", schema=InvoiceDates)
    assert res.output == InvoiceDates(invoice_date="2026-11-03", due_date="2026-12-03")
    assert models.kwargs["config"] is None  # no system_instruction / JSON mode for Gemma
    sent = models.kwargs["contents"]
    assert sent.startswith("SYSTEM") and "<invoice>x</invoice>" in sent and '"invoice_date"' in sent


@pytest.mark.parametrize("reply,expected", [
    ('{"a": 1}', '{"a": 1}'),
    ('```json\n{"a": 1}\n```', '{"a": 1}'),
    ('Sure! {"a": {"b": 2}} Hope that helps.', '{"a": {"b": 2}}'),
])
def test_json_text(reply, expected):
    from pipeline.llm import json_text
    assert json_text(reply) == expected


def test_rate_limits_are_per_model():
    import time
    from pipeline.llm import ModelRateLimits

    limits = ModelRateLimits({"slow": 600}, default=0)  # slow: 100 ms apart, others unlimited
    t0 = time.perf_counter()
    for _ in range(3):
        limits.acquire("slow")
    slow = time.perf_counter() - t0
    t0 = time.perf_counter()
    for _ in range(50):
        limits.acquire("other")
    assert slow >= 0.19 and time.perf_counter() - t0 < 0.05
