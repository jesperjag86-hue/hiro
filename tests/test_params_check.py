"""Hyperparameters are coupled to nodes, and unused ones are flagged."""

from dataclasses import dataclass, field, replace

import pytest

import hyperparams
from main import build_graph, invoice_graph
from pipeline.app import AppSettings, cli
from pipeline.cached import step
from pipeline.graph import compile_graph, connect_steps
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


def test_cache_key_is_hyperparameters_and_input_only(tmp_path, sample_data, mock_gemini):
    """Changing a step's code (not its settings) reuses the cache: delete
    .cache/<step>/ to re-run it (see the README)."""
    from langgraph.graph import END, START, StateGraph

    from pipeline.cache import Cache
    from pipeline.graph import InvoiceOutput, InvoiceState
    from pipeline.handoff import handoff
    from pipeline.llm import RateLimiter
    from pipeline.nodes.amounts import extract_amounts
    from pipeline.nodes.check import check_lines
    from pipeline.nodes.dates import extract_dates
    from pipeline.nodes.lines import extract_lines
    from pipeline.nodes.parse import parse_pdf
    from pipeline.runtime import Runtime

    cfg = get_config()

    def run_with(dates_fn):
        g = StateGraph(InvoiceState, output_schema=InvoiceOutput)
        g.add_node(step("parse", parse_pdf, cfg.parse))
        g.add_node(step("dates", dates_fn, cfg.dates))
        g.add_node(step("amounts", extract_amounts, cfg.amounts))
        g.add_node(step("lines", extract_lines, cfg.lines))
        g.add_node(step("check", check_lines, cfg.check))
        g.add_node("handoff", handoff)
        g.add_edge(START, "parse")
        g.add_edge("parse", "dates")
        g.add_edge("parse", "amounts")
        g.add_edge("parse", "lines")
        g.add_edge("lines", "check")
        g.add_edge(["dates", "amounts", "check"], "handoff")
        g.add_edge("handoff", END)
        rt = Runtime(cache=Cache(tmp_path / ".cache"), limiter=RateLimiter(0))
        pdf = sample_data / "acme_ab" / "invoice_2026_001.pdf"
        out = compile_graph(g, cfg).invoke(
            {"pdf_path": str(pdf), "company": "acme_ab", "run_dir": str(tmp_path / ".run")},
            config={"configurable": {"runtime": rt}},
        )
        return out["results"][0]["cache"]

    def changed_extract_dates(parsed, params, rt):  # "new code", same settings
        return extract_dates(parsed, params, rt)

    assert run_with(extract_dates) == {"parse": "miss", "dates": "miss", "amounts": "miss", "lines": "miss", "check": "miss"}
    assert run_with(changed_extract_dates)["dates"] == "hit"
    import shutil
    shutil.rmtree(tmp_path / ".cache" / "dates")  # what the README says to do after a code change
    assert run_with(changed_extract_dates) == {"parse": "hit", "dates": "miss", "amounts": "hit", "lines": "hit", "check": "hit"}


def test_steps_take_their_input_and_number_from_the_graph():
    from langgraph.graph import START, StateGraph

    from pipeline.graph import InvoiceState
    from pipeline.handoff import handoff

    cfg = get_config()
    g = StateGraph(InvoiceState)
    steps = [step(n, lambda *a: None, getattr(cfg, n)) for n in ("parse", "dates", "amounts", "lines", "check")]
    for s in steps:
        g.add_node(s)
    g.add_node("handoff", handoff)
    g.add_edge(START, "parse")
    g.add_edge("parse", "dates")
    g.add_edge("parse", "amounts")
    g.add_edge("parse", "lines")
    g.add_edge("lines", "check")
    g.add_edge(["dates", "amounts", "check"], "handoff")
    connect_steps(g, cfg)
    assert [(s.name, s.upstream, s.number) for s in steps] == [
        ("parse", None, 1), ("dates", "parse", 2), ("amounts", "parse", 3), ("lines", "parse", 4), ("check", "lines", 5)]


def test_step_with_two_input_steps_is_rejected():
    from langgraph.graph import START, StateGraph

    from pipeline.graph import InvoiceState

    cfg = get_config()
    g = StateGraph(InvoiceState)
    for n in ("parse", "dates", "amounts", "lines", "check"):
        g.add_node(step(n, lambda *a: None, getattr(cfg, n)))
    g.add_edge(START, "parse")
    g.add_edge(START, "dates")
    g.add_edge(["parse", "dates"], "amounts")
    g.add_edge("parse", "lines")
    g.add_edge("lines", "check")
    with pytest.raises(ValueError, match="'amounts' has more than one input step"):
        connect_steps(g, cfg)


def test_node_that_never_ran_is_not_flagged(tmp_path):
    data = tmp_path / ".data" / "x_co"
    data.mkdir(parents=True)
    (data / "broken.pdf").write_bytes(b"not a pdf")
    rec = run_pipeline(get_config(), data_dir=tmp_path / ".data", run_root=tmp_path / ".run",
                       cache_root=tmp_path / ".cache")
    assert rec["params_check"] == {"unused": {}, "not_run": ["parse", "dates", "amounts", "lines", "check"]}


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
    cfg = WithExtra(parse=base.parse, dates=base.dates, amounts=base.amounts, lines=base.lines,
                    check=base.check, run=base.run)
    with pytest.raises(ValueError, match="'vat' has no step"):
        invoice_graph(cfg)


def test_step_without_hyperparameters_fails():
    from langgraph.graph import START, StateGraph

    from pipeline.graph import InvoiceState

    cfg = get_config()
    g = StateGraph(InvoiceState)
    for n in ("parse", "dates", "amounts", "lines", "check"):
        g.add_node(step(n, lambda *a: None, getattr(cfg, n)))
    g.add_node(step("supplier", lambda *a: None, cfg.dates))
    g.add_edge(START, "parse")
    g.add_edge("parse", "dates")
    g.add_edge("parse", "amounts")
    g.add_edge("parse", "lines")
    g.add_edge("lines", "check")
    g.add_edge("parse", "supplier")
    with pytest.raises(ValueError, match="step 'supplier' has no hyperparameter section"):
        compile_graph(g, cfg)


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


def test_later_steps_rerun_only_if_the_upstream_result_changed(tmp_path, sample_data, mock_gemini):
    from pipeline.cache import Cache
    from pipeline.llm import RateLimiter
    from pipeline.runtime import Runtime

    pdf = sample_data / "acme_ab" / "invoice_2026_001.pdf"

    def run():
        rt = Runtime(cache=Cache(tmp_path / ".cache"), limiter=RateLimiter(0))
        out = invoice_graph(get_config()).invoke(
            {"pdf_path": str(pdf), "company": "acme_ab", "run_dir": str(tmp_path / ".run")},
            config={"configurable": {"runtime": rt}},
        )
        return out["results"][0]["cache"]

    import json
    import shutil
    run()
    shutil.rmtree(tmp_path / ".cache" / "parse")  # parse again: same text
    assert run() == {"parse": "miss", "dates": "hit", "amounts": "hit", "lines": "hit", "check": "hit"}

    # Simulate changed parse code: a different cached parse result for this PDF.
    entry = next((tmp_path / ".cache" / "parse").glob("*/result.json"))
    record = json.loads(entry.read_text())
    record["result"]["text"] += "\nnew line"
    entry.write_text(json.dumps(record))
    mock_gemini.answers = [(t + "\nnew line", a) if t in record["result"]["text"] else (t, a)
                           for t, a in mock_gemini.answers]
    # lines reads the new text, finds the same lines: check is not run again
    assert run() == {"parse": "hit", "dates": "miss", "amounts": "miss", "lines": "miss", "check": "hit"}
