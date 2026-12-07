"""Run the pipeline: create the run folder, store the graph, invoke it in
parallel and write run.json."""

from __future__ import annotations

import subprocess
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from .cache import Cache, NoCache, atomic_write_json
from .graph import NodeSpec
from .graph_image import GraphImageStyle, render_graph_png
from .hashing import canonical_json, params_hash, sha256_text
from .params import node_params, trackable_fields

if TYPE_CHECKING:
    from hyperparams import PipelineConfig
from .llm import ModelRateLimits, default_llm_factories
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
    run_root.mkdir(parents=True, exist_ok=True)
    n = 1
    while True:  # several runs in the same second (e.g. parallel uploads) get -2, -3, ...
        run_dir = run_root / (stamp if n == 1 else f"{stamp}-{n}")
        try:
            run_dir.mkdir()
            return run_dir
        except FileExistsError:
            n += 1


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


def params_check(cfg: PipelineConfig, results: list[dict[str, Any]]) -> dict[str, Any]:
    """Fields (set, not None) that no node read in this run.

    A node whose reads are unknown for every PDF (it never succeeded, or only
    hit cache entries written before tracking existed) is reported as not_run.
    """
    unused: dict[str, list[str]] = {}
    not_run: list[str] = []
    for node, params in node_params(cfg).items():
        seen = [r["used_params"].get(node) for r in results if r.get("used_params")]
        seen = [u for u in seen if u is not None]
        if not seen:
            not_run.append(node)
            continue
        used = set().union(*seen)
        missing = [f for f in trackable_fields(params) if f not in used]
        if missing:
            unused[node] = missing
    return {"unused": unused, "not_run": not_run}


def export_graph(
    graph,
    cfg: PipelineConfig,
    nodes: tuple[NodeSpec, ...],
    run_dir: Path,
    style: GraphImageStyle,
) -> dict[str, Any]:
    """Store the compiled graph in the run folder.

    graph.mmd   Mermaid diagram (renders on GitHub / in VS Code)
    graph.json  nodes and edges; hashed nodes carry their params class and hash
    graph.png   picture of the graph (rendered offline, see graph_image.py)
    Returns the summary stored in run.json, including a structure hash that is
    equal for two runs exactly when their graphs have the same nodes and edges.
    """
    drawable = graph.get_graph(xray=True)
    params_by_graph_node = {spec.graph_node: getattr(cfg, spec.name) for spec in nodes}
    graph_nodes = []
    for node_id, node in sorted(drawable.nodes.items()):
        entry: dict[str, Any] = {"id": node_id, "name": node.name}
        params = params_by_graph_node.get(node.name)
        if params is not None:
            entry["params"] = {"class": type(params).__name__, "hash": params_hash(params)}
        graph_nodes.append(entry)
    edges = sorted(
        (
            {"source": e.source, "target": e.target, "conditional": bool(e.conditional)}
            for e in drawable.edges
        ),
        key=lambda e: (e["source"], e["target"]),
    )
    structure = {"nodes": [n["id"] for n in graph_nodes], "edges": edges}
    structure_hash = sha256_text(canonical_json(structure))[:16]

    (run_dir / "graph.mmd").write_text(drawable.draw_mermaid(), encoding="utf-8")
    atomic_write_json(
        run_dir / "graph.json",
        {"structure_hash": structure_hash, "nodes": graph_nodes, "edges": edges},
    )
    render_graph_png(
        graph_nodes, edges, run_dir / "graph.png",
        style=style,
        title=f"Run {run_dir.name}  |  graph {structure_hash}",
    )
    return {"structure_hash": structure_hash, "files": ["graph.mmd", "graph.json", "graph.png"]}


def correct_cell(evaluation: dict[str, Any] | None) -> str:
    """'6/6', '5/6 (wrong: net)', or '' when there is no answer file."""
    if not evaluation or not evaluation.get("answer_file"):
        return ""
    wrong = [k for k, v in evaluation["keys"].items() if not v["correct"]]
    cell = f"{evaluation['correct']}/{evaluation['total']}"
    return f"{cell} (wrong: {', '.join(wrong)})" if wrong else cell


def summary_rows(
    results: list[dict[str, Any]], data_dir: Path, evaluations: dict[str, dict] | None = None
) -> list[dict[str, Any]]:
    """One row per PDF: where it is, what was extracted, how it went, and (in
    development runs) how many keys match its answer file."""
    evaluations = evaluations or {}
    rows = []
    for r in results:
        pdf = Path(r["pdf_path"])
        try:
            pdf = pdf.relative_to(data_dir)
        except ValueError:
            pass
        rows.append({
            "pdf": str(pdf),
            "status": r["status"],
            "invoice_date": r.get("invoice_date"),
            "due_date": r.get("due_date"),
            "currency": r.get("currency"),
            "net": r.get("net"),
            "vat": r.get("vat"),
            "total": r.get("total"),
            "cache": ", ".join(f"{n} {c}" for n, c in r.get("cache", {}).items() if c),
            "correct": correct_cell(evaluations.get(r["pdf_path"])),
            "problems": "; ".join(r["errors"] + r.get("warnings", [])),
        })
    return rows


def write_summary(
    run_dir: Path,
    results: list[dict[str, Any]],
    data_dir: Path,
    evaluations: dict[str, dict] | None = None,
    score: dict[str, Any] | None = None,
) -> None:
    """summary.csv (spreadsheets) and summary.md (readable in an editor)."""
    import csv

    rows = summary_rows(results, data_dir, evaluations)
    columns = ["pdf", "status", "invoice_date", "due_date", "currency", "net", "vat", "total", "cache",
               *(["correct"] if score else []), "problems"]
    with open(run_dir / "summary.csv", "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)

    def cell(v: Any) -> str:
        return "" if v is None else str(v).replace("|", "\\|")

    lines = [
        f"# Run {run_dir.name}",
        "",
        "Each PDF's folder holds the output of every step: `1_parse.md`, `2_dates.json`, "
        "`3_amounts.json`, `handoff.json`, and `nodes.json` (status, cache hit/miss, timing).",
        "",
        "| " + " | ".join(columns) + " |",
        "|" + "---|" * len(columns),
    ]
    lines += ["| " + " | ".join(cell(row[c]) for c in columns) + " |" for row in rows]
    if score:
        lines += ["", "## Accuracy against the answer files", "", score_line(score), "",
                  "| key | correct | accuracy |", "|---|---|---|"]
        lines += [f"| {k} | {v['correct']}/{v['total']} | {v['accuracy']:.0%} |" for k, v in score["per_key"].items()]
    (run_dir / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def score_line(score: dict[str, Any]) -> str:
    """One line, e.g. 'all keys right: 8/9 invoices | invoice_date 9/9 | net 8/9 | ...'."""
    if not score["with_answer_file"]:
        return "no answer files found (<name>.json next to the PDFs)"
    keys = " | ".join(f"{k} {v['correct']}/{v['total']}" for k, v in score["per_key"].items())
    return f"all keys right: {score['all_keys_correct']}/{score['with_answer_file']} invoices | {keys}"


def run_pipeline(
    graph,
    cfg: PipelineConfig,
    nodes: tuple[NodeSpec, ...],
    *,
    image_style: GraphImageStyle | None = None,
    data_dir: str | Path = ".data",
    run_root: str | Path = ".run",
    cache_root: str | Path = ".cache",
    downstream: Callable[[dict[str, Any]], None] | None = None,
    llamaparse: Callable[..., Any] | None = None,
    max_concurrency: int | None = None,
) -> dict[str, Any]:
    """Invoke a compiled run graph (see main.build_graph) for ``cfg``.
    ``nodes`` are the node specs the graph was built from.

    Returns the run record (also written to <run_dir>/run.json)."""
    run_dir = new_run_dir(Path(run_root))
    concurrency = max_concurrency or cfg.run.max_concurrency
    record: dict[str, Any] = {
        "run_dir": str(run_dir),
        "started_at": datetime.now(timezone.utc).isoformat(),
        "git_commit": git_commit(),
        "data_dir": str(data_dir),
        "cache_root": str(cache_root),
        "max_concurrency": concurrency,
        "llm_requests_per_minute": cfg.run.llm_requests_per_minute,
        "hyperparameters": {
            name: {"class": type(p).__name__, "hash": params_hash(p), "params": asdict(p)}
            for name, p in node_params(cfg).items()
        },
    }
    record["graph"] = export_graph(graph, cfg, nodes, run_dir, image_style or GraphImageStyle())
    atomic_write_json(run_dir / "run.json", record)

    rt = Runtime(
        cache=Cache(cache_root),
        limiter=ModelRateLimits.from_settings(cfg.run),
        llm_factories=default_llm_factories(cfg.run.llm_retries),
        downstream=downstream,
        llamaparse=llamaparse,
    )
    final = graph.invoke(
        {"data_dir": str(data_dir), "run_dir": str(run_dir), "results": []},
        config={"configurable": {"runtime": rt}, "max_concurrency": concurrency},
    )

    results = sorted(final.get("results", []), key=lambda r: r["pdf_path"])
    record["finished_at"] = datetime.now(timezone.utc).isoformat()
    record["summary"] = summarize(results, rt.llm_calls)
    record["params_check"] = params_check(cfg, results)
    evaluations = {e["pdf_path"]: e for e in final.get("evaluations", [])}
    if "score" in final:  # development runs (evaluate=True)
        record["score"] = final["score"]
        record["evaluations"] = sorted(evaluations.values(), key=lambda e: e["pdf_path"])
    write_summary(run_dir, results, Path(data_dir), evaluations, final.get("score"))
    record["results"] = results
    atomic_write_json(run_dir / "run.json", record)
    return record


def run_in_memory(
    graph,
    cfg: PipelineConfig,
    pdf_bytes: bytes,
    file_name: str,
    *,
    llamaparse: Callable[..., Any] | None = None,
    limiter: ModelRateLimits | None = None,
) -> dict[str, Any]:
    """Run one PDF through a compiled run graph without touching the disk:
    no run folder, no cache, no copy of the PDF. Returns the PDF's result
    (status, invoice, steps, errors, ...). Pass ``limiter`` to share the LLM
    rate limits across requests (the server does)."""
    rt = Runtime(
        cache=NoCache(),
        limiter=limiter or ModelRateLimits.from_settings(cfg.run),
        llm_factories=default_llm_factories(cfg.run.llm_retries),
        llamaparse=llamaparse,
        persist=False,
    )
    final = graph.invoke(
        {"pdfs": [{"pdf_path": file_name, "pdf_bytes": pdf_bytes, "company": ""}], "results": []},
        config={"configurable": {"runtime": rt}, "max_concurrency": cfg.run.max_concurrency},
    )
    return final["results"][0]
