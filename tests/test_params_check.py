"""Hyperparameters are coupled to nodes, and unused ones are flagged."""

from dataclasses import dataclass, field, replace

import pytest

import hyperparams
from main import build_graph, invoice_graph
from pipeline.app import AppSettings, cli
from pipeline.graph import NodeSpec, check_config, invoice_nodes
from tests.conftest import get_config, run_pipeline
from hyperparams import PipelineConfig
from pipeline.params_tracking import TrackedParams


def stray_config() -> PipelineConfig:
    """A rules config that still sets LLM-only settings: those have no effect."""
    cfg = get_config("rules")
    return replace(cfg, dates=replace(cfg.dates, model="claude-haiku-5-5", prompt="{text}"))


def stray_unused() -> dict[str, list[str]]:
    return {"dates": ["model", "prompt"]}


def run(cfg, w, llm, **kw):
    return run_pipeline(cfg, data_dir=w["data"], run_root=w["runs"], cache_root=w["cache"], llm=llm, **kw)


def test_tracked_params_records_reads_only():
    p = TrackedParams(get_config("llm").dates)
    assert p.method == "llm" and p.used == {"method"}
    with pytest.raises(AttributeError):
        p.method = "rules"


def test_rules_config_flags_nothing(workdir, fake_llm):
    rec = run(get_config("rules"), workdir, fake_llm)
    assert rec["params_check"] == {"unused": {}, "not_run": []}


def test_setting_that_has_no_effect_is_flagged(workdir, fake_llm):
    rec = run(stray_config(), workdir, fake_llm)
    assert rec["params_check"] == {"unused": stray_unused(), "not_run": []}


def test_llm_config_flags_nothing(workdir, fake_llm):
    rec = run(get_config("llm"), workdir, fake_llm)
    assert rec["params_check"] == {"unused": {}, "not_run": []}


def test_cached_run_reports_the_same(workdir, fake_llm):
    run(stray_config(), workdir, fake_llm)
    second = run(stray_config(), workdir, fake_llm)
    assert second["summary"]["cache_misses"] == 0
    assert second["params_check"]["unused"] == stray_unused()


def test_llm_method_without_model_fails_per_pdf(workdir, fake_llm):
    cfg = get_config("llm")
    rec = run(replace(cfg, dates=replace(cfg.dates, model=None)), workdir, fake_llm)
    assert rec["summary"]["partial"] == 3
    assert "needs model" in rec["results"][0]["errors"][0]


def test_code_version_bump_invalidates_only_that_node(tmp_path, repo_root, fake_llm, sample_data):
    from langgraph.graph import END, START, StateGraph

    from pipeline.cache import Cache
    from pipeline.graph import InvoiceOutput, InvoiceState, add_invoice_nodes
    from pipeline.llm import RateLimiter
    from pipeline.runtime import Runtime

    def run_with(nodes):
        g = StateGraph(InvoiceState, output_schema=InvoiceOutput)
        add_invoice_nodes(g, get_config("rules"), nodes)
        g.add_edge(START, "parse")
        g.add_edge("parse", "extract_dates")
        g.add_edge("parse", "extract_amounts")
        g.add_edge(["extract_dates", "extract_amounts"], "handoff")
        g.add_edge("handoff", END)
        rt = Runtime(cache=Cache(tmp_path / ".cache"), limiter=RateLimiter(0), llm=fake_llm)
        pdf = sample_data / "acme_ab" / "invoice_2026_001.pdf"
        out = g.compile().invoke(
            {"pdf_path": str(pdf), "company": "acme_ab", "run_dir": str(tmp_path / ".run")},
            config={"configurable": {"runtime": rt}},
        )
        return {e: n for e, n in out["results"][0].items() if e in ("hits", "misses")}

    nodes = invoice_nodes()
    assert run_with(nodes) == {"hits": 0, "misses": 3}
    assert run_with(nodes) == {"hits": 3, "misses": 0}
    bumped = tuple(replace(n, version="99") if n.name == "dates" else n for n in nodes)
    assert run_with(bumped) == {"hits": 2, "misses": 1}


def test_node_that_never_ran_is_not_flagged(tmp_path, fake_llm):
    data = tmp_path / ".data" / "x_co"
    data.mkdir(parents=True)
    (data / "broken.pdf").write_bytes(b"not a pdf")
    rec = run_pipeline(get_config("rules"), data_dir=tmp_path / ".data", run_root=tmp_path / ".run",
                       cache_root=tmp_path / ".cache", llm=fake_llm)
    assert rec["params_check"] == {"unused": {}, "not_run": ["parse", "dates", "amounts"]}


def test_params_section_without_node_fails():
    @dataclass(frozen=True)
    class VatParams:
        rate: float = 25.0

    @dataclass(frozen=True)
    class WithExtra(PipelineConfig):
        vat: VatParams = field(default_factory=VatParams)

    base = get_config("rules")
    cfg = WithExtra(parse=base.parse, dates=base.dates, amounts=base.amounts, run=base.run)
    with pytest.raises(ValueError, match="'vat' has no node"):
        invoice_graph(cfg)


def test_node_without_params_fails():
    nodes = invoice_nodes() + (NodeSpec("supplier", lambda *a: None, "supplier", "parsed", "extract_supplier", version="1"),)
    with pytest.raises(ValueError, match="'supplier' has no params"):
        check_config(get_config("rules"), nodes)


def test_strict_cli_exits_2_on_unused(workdir, capsys):
    from types import SimpleNamespace

    app = AppSettings(env_file=str(workdir["root"] / "no.env"), data_dir=str(workdir["data"]),
                      runs_dir=str(workdir["runs"]), cache_dir=str(workdir["cache"]))
    clean = SimpleNamespace(PipelineConfig=lambda: get_config("rules"))
    stray = SimpleNamespace(PipelineConfig=stray_config)
    assert cli(build_graph, clean, ["--strict"], app) == 0
    assert cli(build_graph, stray, [], app) == 0
    assert "WARN unused params: dates.model, dates.prompt" in capsys.readouterr().err
    assert cli(build_graph, stray, ["--strict"], app) == app.exit_unused_params

def test_prompts_from_hyperparams_are_sent(workdir, fake_llm):
    cfg = get_config("llm")
    run(cfg, workdir, fake_llm)
    sent = fake_llm.last_request
    assert sent["system"] in (cfg.dates.system_prompt, cfg.amounts.system_prompt)
    assert sent["prompt"].startswith("<invoice>\n") and sent["prompt"].endswith("\n</invoice>")
    assert "{text}" not in sent["prompt"]


def test_prompt_without_text_placeholder_fails(workdir, fake_llm):
    cfg = get_config("llm")
    rec = run(replace(cfg, amounts=replace(cfg.amounts, prompt="no placeholder")), workdir, fake_llm)
    assert rec["summary"]["partial"] == 3
    assert "must contain {text}" in rec["results"][0]["errors"][0]
