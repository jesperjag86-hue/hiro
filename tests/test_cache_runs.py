import json

from pipeline.hyperparams import AmountParams, DateParams, PipelineConfig
from pipeline.runner import run_pipeline


def llm_cfg(**amounts):
    return PipelineConfig(dates=DateParams(method="llm"), amounts=AmountParams(method="llm", **amounts))


def run(cfg, w, llm):
    return run_pipeline(cfg, data_dir=w["data"], run_root=w["runs"], cache_root=w["cache"], llm=llm)


def test_second_run_is_all_hits_and_no_llm_calls(workdir, fake_llm):
    first = run(llm_cfg(), workdir, fake_llm)
    assert first["summary"]["cache_misses"] == 9
    assert fake_llm.calls == 6 == first["summary"]["llm_calls"]
    assert first["summary"]["input_tokens"] == 600

    second = run(llm_cfg(), workdir, fake_llm)
    s = second["summary"]
    assert s["cache_hit_rate"] == 1.0 and s["cache_misses"] == 0
    assert s["llm_calls"] == 0 and fake_llm.calls == 6
    assert s["input_tokens"] == 0


def test_changing_amount_params_reuses_parse_and_dates(workdir, fake_llm):
    run(llm_cfg(), workdir, fake_llm)
    rec = run(llm_cfg(currency_default="EUR"), workdir, fake_llm)
    for r in rec["results"]:
        assert (r["hits"], r["misses"]) == (2, 1)
    assert rec["summary"]["llm_calls"] == 3


def test_renamed_pdf_still_hits_cache(workdir, fake_llm):
    run(llm_cfg(), workdir, fake_llm)
    src = workdir["data"] / "acme_ab" / "invoice_2026_001.pdf"
    src.rename(src.with_name("renamed.pdf"))
    rec = run(llm_cfg(), workdir, fake_llm)
    assert rec["summary"]["cache_misses"] == 0


def test_run_folder_record(workdir, fake_llm):
    rec = run(llm_cfg(), workdir, fake_llm)
    run_dir = workdir["runs"] / rec["run_dir"].split("/")[-1]
    on_disk = json.loads((run_dir / "run.json").read_text())
    assert set(on_disk["hyperparameters"]) == {"parse", "dates", "amounts"}
    assert all(len(h["hash"]) == 16 for h in on_disk["hyperparameters"].values())
    assert on_disk["started_at"] and on_disk["finished_at"] and "git_commit" in on_disk
    assert on_disk["summary"]["pdfs"] == 3

    inv = run_dir / "acme_ab" / "invoice_2026_001"
    assert sorted(p.name for p in inv.iterdir()) == ["amounts.json", "dates.json", "handoff.json", "parse.json"]
    pointer = json.loads((inv / "parse.json").read_text())
    assert pointer["cache"] == "miss" and "result" not in pointer
    cached = json.loads(open(pointer["cache_path"]).read())
    assert cached["key"] == pointer["key"] and cached["result"]["page_count"] == 1


def test_cache_has_no_temp_files_left(workdir, fake_llm):
    run(llm_cfg(), workdir, fake_llm)
    assert not [p for p in workdir["cache"].rglob("*") if p.name.endswith(".tmp")]
