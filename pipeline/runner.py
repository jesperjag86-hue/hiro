"""Run the pipeline: create the run folder, invoke the outer graph in
parallel and write run.json."""

from __future__ import annotations

import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .cache import Cache, atomic_write_json
from .graph import build_run_graph
from .hashing import params_hash
from .hyperparams import PipelineConfig
from .llm import LLMClient, RateLimiter
from .runtime import Runtime


def git_commit(cwd: Path | None = None) -> str | None:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=cwd, capture_output=True, text=True, timeout=5
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    dirty = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=no"], cwd=cwd, capture_output=True, text=True
    ).stdout.strip()
    return out.stdout.strip() + ("-dirty" if dirty else "")


def new_run_dir(run_root: Path) -> Path:
    stamp = datetime.now().strftime("%Y-%m-%dT%H-%M-%S")
    run_dir = run_root / stamp
    n = 1
    while run_dir.exists():  # two runs in the same second
        n += 1
        run_dir = run_root / f"{stamp}-{n}"
    run_dir.mkdir(parents=True)
    return run_dir


def summarize(results: list[dict[str, Any]], llm_calls: int) -> dict[str, Any]:
    hits = sum(r["hits"] for r in results)
    misses = sum(r["misses"] for r in results)
    return {
        "pdfs": len(results),
        "ok": sum(1 for r in results if r["status"] == "ok"),
        "partial": sum(1 for r in results if r["status"] == "partial"),
        "failed": sum(1 for r in results if r["status"] == "failed"),
        "cache_hits": hits,
        "cache_misses": misses,
        "cache_hit_rate": round(hits / (hits + misses), 4) if hits + misses else None,
        "llm_calls": llm_calls,
        "input_tokens": sum(r["input_tokens"] for r in results),
        "output_tokens": sum(r["output_tokens"] for r in results),
        "failures": [
            {"pdf_path": r["pdf_path"], "errors": r["errors"]} for r in results if r["errors"]
        ],
    }


def run_pipeline(
    cfg: PipelineConfig,
    *,
    data_dir: str | Path = ".data",
    run_root: str | Path = ".run",
    cache_root: str | Path = ".cache",
    llm: LLMClient | None = None,
    downstream: Callable[[dict[str, Any]], None] | None = None,
    max_concurrency: int | None = None,
) -> dict[str, Any]:
    """Returns the run record (also written to <run_dir>/run.json)."""
    run_dir = new_run_dir(Path(run_root))
    concurrency = max_concurrency or cfg.run.max_concurrency
    record: dict[str, Any] = {
        "run_dir": str(run_dir),
        "started_at": datetime.now(timezone.utc).isoformat(),
        "git_commit": git_commit(),
        "data_dir": str(data_dir),
        "cache_root": str(cache_root),
        "max_concurrency": concurrency,
        "requests_per_second": cfg.run.requests_per_second,
        "hyperparameters": {
            name: {"class": type(p).__name__, "hash": params_hash(p), "params": p.__dict__}
            for name, p in cfg.node_params().items()
        },
    }
    atomic_write_json(run_dir / "run.json", record)

    rt = Runtime(
        cache=Cache(cache_root),
        limiter=RateLimiter(cfg.run.requests_per_second),
        llm=llm,
        downstream=downstream,
    )
    graph = build_run_graph(cfg)
    final = graph.invoke(
        {"data_dir": str(data_dir), "run_dir": str(run_dir), "results": []},
        config={"configurable": {"runtime": rt}, "max_concurrency": concurrency},
    )

    results = sorted(final.get("results", []), key=lambda r: r["pdf_path"])
    record["finished_at"] = datetime.now(timezone.utc).isoformat()
    record["summary"] = summarize(results, rt.llm_calls)
    record["results"] = results
    atomic_write_json(run_dir / "run.json", record)
    return record
