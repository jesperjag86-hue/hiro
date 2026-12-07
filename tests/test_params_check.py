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
    """Local PyMuPDF parsing with a LlamaParse-only setting: it has no effect."""
    cfg = get_config("llm")
    return replace(cfg, parse=replace(cfg.parse, result_type="markdown"))


def stray_unused() -> dict[str, list[str]]:
    return {"parse": ["result_type"]}


def run(cfg, w, **kw):
    return run_pipeline(cfg, data_dir=w["data"], run_root=w["runs"], cache_root=w["cache"], **kw)


def test_tracked_params_records_reads_only():
    p = TrackedParams(get_config("llm").dates)
    assert p.provider == "gemini" and p.used == {"provider"}
    with pytest.raises(AttributeError):
        p.provider = "anthropic"


def test_setting_that_has_no_effect_is_flagged(workdir, mock_gemini):
    rec = run(stray_config(), workdir)
    assert rec["params_check"] == {"unused": stray_unused(), "not_run": []}


def test_default_config_flags_nothing(workdir, mock_gemini):
    rec = run(get_config(), workdir)
    assert rec["params_check"] == {"unused": {}, "not_run": []}


def test_cached_run_reports_the_same(workdir, mock_gemini):
    run(stray_config(), workdir)
    second = run(stray_config(), workdir)
    assert second["summary"]["cache_misses"] == 0
    assert second["params_check"]["unused"] == stray_unused()


def test_llm_step_without_model_fails_per_pdf(workdir, mock_gemini):
    cfg = get_config()
    rec = run(replace(cfg, dates=replace(cfg.dates, model="")), workdir)
    assert rec["summary"]["partial"] == 3
    assert "needs model" in rec["results"][0]["errors"][0]


def test_code_version_bump_invalidates_only_that_node(tmp_path, sample_data, mock_gemini):
    from langgraph.graph import END, START, StateGraph

    from pipeline.cache import Cache
    from pipeline.graph import InvoiceOutput, InvoiceState, add_invoice_nodes
    from pipeline.llm import RateLimiter
    from pipeline.runtime import Runtime

    def run_with(nodes):
        g = StateGraph(InvoiceState, output_schema=InvoiceOutput)
        add_invoice_nodes(g, get_config(), nodes)
        g.add_edge(START, "parse")
        g.add_edge("parse", "extract_dates")
        g.add_edge("parse", "extract_amounts")
        g.add_edge(["extract_dates", "extract_amounts"], "handoff")
        g.add_edge("handoff", END)
        rt = Runtime(cache=Cache(tmp_path / ".cache"), limiter=RateLimiter(0))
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


def test_node_that_never_ran_is_not_flagged(tmp_path):
    data = tmp_path / ".data" / "x_co"
    data.mkdir(parents=True)
    (data / "broken.pdf").write_bytes(b"not a pdf")
    rec = run_pipeline(get_config(), data_dir=tmp_path / ".data", run_root=tmp_path / ".run",
                       cache_root=tmp_path / ".cache")
    assert rec["params_check"] == {"unused": {}, "not_run": ["parse", "dates", "amounts"]}


def test_prompts_from_hyperparams_are_sent(workdir, mock_gemini):
    cfg = get_config()
    run(cfg, workdir)
    flash = next(c for c in mock_gemini.calls if c["model"] == cfg.amounts.model)
    assert flash["config"].system_instruction == cfg.amounts.system_prompt
    assert flash["contents"].startswith("<invoice>\n") and flash["contents"].endswith("\n</invoice>")
    gemma = next(c for c in mock_gemini.calls if c["model"] == cfg.dates.model)
    assert gemma["contents"].startswith(cfg.dates.system_prompt.strip())  # Gemma: one message
    assert all("{text}" not in c["contents"] for c in mock_gemini.calls)


def test_prompt_without_text_placeholder_fails(workdir, mock_gemini):
    cfg = get_config()
    rec = run(replace(cfg, amounts=replace(cfg.amounts, prompt="no placeholder")), workdir)
    assert rec["summary"]["partial"] == 3
    assert "must contain {text}" in rec["results"][0]["errors"][0]


def test_params_section_without_node_fails():
    @dataclass(frozen=True)
    class VatParams:
        rate: float = 25.0

    @dataclass(frozen=True)
    class WithExtra(PipelineConfig):
        vat: VatParams = field(default_factory=VatParams)

    base = get_config("llm")
    cfg = WithExtra(parse=base.parse, dates=base.dates, amounts=base.amounts, run=base.run)
    with pytest.raises(ValueError, match="'vat' has no node"):
        invoice_graph(cfg)


def test_node_without_params_fails():
    nodes = invoice_nodes() + (NodeSpec("supplier", lambda *a: None, "supplier", "parsed", "extract_supplier", version="1"),)
    with pytest.raises(ValueError, match="'supplier' has no params"):
        check_config(get_config("llm"), nodes)


def test_strict_cli_exits_2_on_unused(workdir, mock_gemini, capsys):
    from types import SimpleNamespace

    app = AppSettings(env_file=str(workdir["root"] / "no.env"), data_dir=str(workdir["data"]),
                      runs_dir=str(workdir["runs"]), cache_dir=str(workdir["cache"]))
    clean = SimpleNamespace(PipelineConfig=lambda: get_config("llm"))
    stray = SimpleNamespace(PipelineConfig=stray_config)
    assert cli(build_graph, clean, ["--strict"], app) == 0
    assert cli(build_graph, stray, [], app) == 0
    assert "WARN unused params: parse.result_type" in capsys.readouterr().err
    assert cli(build_graph, stray, ["--strict"], app) == app.exit_unused_params
