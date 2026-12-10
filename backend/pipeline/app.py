"""Application plumbing behind main.py: config discovery, the CLI and the
run summary. Nothing here needs editing to change hyperparameters or the graph.
"""

from __future__ import annotations

import argparse
import inspect
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Any, Callable

from .runner import run_pipeline, score_line

if TYPE_CHECKING:
    from hyperparams import PipelineConfig

type GraphBuilder = Callable[[PipelineConfig], Any]


@dataclass(frozen=True)
class AppSettings:
    """CLI defaults and exit codes."""

    env_file: str = "../deploy/docker/.env"  # from backend/
    data_dir: str = ".data"
    runs_dir: str = ".run"
    cache_dir: str = ".cache"
    max_upload_mb: float = 25
    host: str = "127.0.0.1"
    port: int = 8010  # --serve locally (8000 is taken here); the Docker image passes --port 8000
    exit_failed_pdfs: int = 1
    exit_unused_params: int = 2


def load_config(hyperparams: ModuleType) -> PipelineConfig:
    """The configuration: the class defaults in hyperparams.py."""
    return hyperparams.PipelineConfig()


def run(build_graph: GraphBuilder, cfg: PipelineConfig, evaluate: bool = False, **kwargs: Any) -> dict[str, Any]:
    """Build the graph for cfg and run it. ``evaluate`` adds the development-only
    evaluation nodes (answer files). kwargs go to run_pipeline."""
    graph = build_graph(cfg, evaluate=True) if evaluate else build_graph(cfg)
    return run_pipeline(graph, cfg, **kwargs)


def load_env(path: str | Path) -> list[str]:
    """Put the .env file's non-empty values into os.environ, never overriding
    variables already set. Empty values are skipped so a blank
    ANTHROPIC_API_KEY= does not hide an `ant auth login` profile.
    Returns the names that were set."""
    from dotenv import dotenv_values

    loaded = []
    for name, value in dotenv_values(path).items():
        if value and name not in os.environ:
            os.environ[name] = value
            loaded.append(name)
    return loaded


def drop_empty_env(names: tuple[str, ...]) -> None:
    """Remove variables that are set but empty (Docker's env_file turns
    "ANTHROPIC_API_KEY=" into an empty value, which SDKs would use as a key)."""
    for name in names:
        if os.environ.get(name) == "":
            del os.environ[name]


def cli(
    build_graph: GraphBuilder,
    hyperparams: ModuleType,
    argv: list[str] | None = None,
    app: AppSettings | None = None,
) -> int:
    app = app or AppSettings()

    ap = argparse.ArgumentParser(description="Run the cached invoice pipeline.")
    ap.add_argument("--strict", action="store_true", help="fail when a hyperparameter is unused")
    ap.add_argument("--data", default=app.data_dir, help="input folder, one subfolder per company")
    ap.add_argument("--runs", default=app.runs_dir, help="where run folders are created")
    ap.add_argument("--cache", default=app.cache_dir, help="node result cache")
    ap.add_argument("--max-concurrency", type=int, default=None, help="override run.max_concurrency")
    ap.add_argument("--serve", action="store_true",
                    help="run as an HTTP API (POST /invoices): no files are read or written; "
                         "API keys come from environment variables, not .env")
    ap.add_argument("--require-read-only", action="store_true",
                    help="--serve: refuse to start unless the filesystem is read-only (used by the Docker image)")
    ap.add_argument("--host", default=app.host, help="--serve: address to listen on (0.0.0.0 in Docker)")
    ap.add_argument("--port", type=int, default=app.port, help="--serve: port")
    args = ap.parse_args(argv)

    if not args.serve:  # the server reads no files: keys come from the environment only
        load_env(app.env_file)
    drop_empty_env(("LLAMA_CLOUD_API_KEY", "LLAMA_CLOUD_BASE_URL", "ANTHROPIC_API_KEY",
                    "GEMINI_API_KEY", "GOOGLE_API_KEY", "GROQ_API_KEY"))

    cfg = load_config(hyperparams)
    if args.serve:
        from production import refuse_unsafe, services_in

        from .server import create_app, require_read_only_filesystem, serve

        refuse_unsafe(os.environ, services=services_in(cfg))  # HORIZON_ENV=prod: approved services only

        if args.require_read_only:
            require_read_only_filesystem()

        serve(create_app(build_graph, cfg, app), args.host, args.port)
        return 0
    record = run(
        build_graph,
        cfg,
        evaluate=True,  # development run: score against the answer files next to the PDFs
        data_dir=args.data,
        run_root=args.runs,
        cache_root=args.cache,
        max_concurrency=args.max_concurrency,
    )
    unused = report(record)
    if args.strict and unused:
        return app.exit_unused_params
    return app.exit_failed_pdfs if record["summary"]["failed"] else 0


def report(record: dict[str, Any]) -> list[str]:
    """Print the run summary; return the unused params as 'node.field'."""
    s = record["summary"]
    print(f"Run folder: {record['run_dir']}")
    print(
        f"PDFs: {s['pdfs']}  ok: {s['ok']}  partial: {s['partial']}  failed: {s['failed']}  "
        f"cache hits: {s['cache_hits']}  misses: {s['cache_misses']}  "
        f"LLM calls: {s['llm_calls']}  tokens in/out: {s['input_tokens']}/{s['output_tokens']}"
    )
    for f in s["failures"]:
        print(f"  FAIL {f['pdf_path']}: {json.dumps(f['errors'])}", file=sys.stderr)
    if "score" in record:
        print(f"Accuracy: {score_line(record['score'])}")

    check = record["params_check"]
    unused = [f"{node}.{name}" for node, names in check["unused"].items() for name in names]
    if unused:
        print(f"WARN unused params: {', '.join(unused)}", file=sys.stderr)
    if check["not_run"]:
        print(f"NOTE params not checked (node never ran): {', '.join(check['not_run'])}", file=sys.stderr)
    return unused
