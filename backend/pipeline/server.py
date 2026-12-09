"""HTTP API: send a PDF, get the extracted invoice back. No file is read or written.

    python main.py --serve [--host 0.0.0.0] [--port 8000]

    POST /invoices   body = the PDF bytes, Content-Type: application/pdf
                     curl --data-binary @invoice.pdf -H "Content-Type: application/pdf" .../invoices
    GET  /health

The graph is compiled once at start-up. A request is handled entirely in
memory: the body is read into RAM (not a multipart upload, which would spool
large files to a temporary file), the PDF is parsed from its bytes, and there
is no run folder and no cache. API keys come from environment variables.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict
from typing import TYPE_CHECKING, Any, Callable

from urllib.parse import unquote

from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

from .handoff import HandoffPayload
from .hashing import canonical_json, sha256_text
from .llm import ModelRateLimits
from .runner import run_in_memory

if TYPE_CHECKING:
    from hyperparams import PipelineConfig

    from .app import AppSettings


class StepReport(BaseModel):
    """One step of the pipeline for this invoice (see pipeline/cached.py)."""

    status: str
    started_at: str | None = None  # when the step started (UTC, ISO 8601)
    cache: str | None = None
    key: str | None = None
    seconds: float | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    used_params: list[str] | None = None
    error: str | None = None


class SettingsReport(BaseModel):
    """The hyperparameters this answer was made with (hyperparams.py), so a stored
    answer always says which settings produced it."""

    hash: str  # short hash of `params`: the same settings give the same hash
    params: dict[str, Any]


class InvoiceResponse(BaseModel):
    """What POST /invoices returns (documented at /openapi.json)."""

    status: str
    invoice: HandoffPayload
    steps: dict[str, StepReport]
    problems: list[str]
    settings: SettingsReport


def settings_report(cfg: PipelineConfig) -> dict[str, Any]:
    params = json.loads(canonical_json(asdict(cfg)))  # JSON types (tuples become lists)
    return {"hash": sha256_text(canonical_json(params))[:16], "params": params}


def create_app(
    build_graph: Callable[[PipelineConfig], Any],
    cfg: PipelineConfig,
    app: AppSettings,
    **runtime: Any,  # tests: llamaparse=... fake, limiter=...
) -> FastAPI:
    graph = build_graph(cfg)
    settings = settings_report(cfg)
    preload_libraries(cfg)
    # One set of per-model LLM rate limits for all requests: provider limits
    # (e.g. Gemini free tier) apply per project and model, not per request.
    runtime.setdefault("limiter", ModelRateLimits.from_settings(cfg.run))
    max_bytes = int(app.max_upload_mb * 1024 * 1024)
    api = FastAPI(title="Invoice pipeline", version="1")

    @api.get("/health")
    def health() -> dict[str, Any]:
        return {"status": "ok"}

    @api.post("/invoices", response_model=InvoiceResponse, response_model_exclude_none=True)
    async def process_invoice(request: Request) -> dict[str, Any]:
        """Send the PDF as the raw request body (Content-Type: application/pdf)."""
        if request.headers.get("content-type", "").split(";")[0].strip() != "application/pdf":
            raise HTTPException(415, "Send the PDF as the request body with Content-Type: application/pdf")
        chunks, size = [], 0
        async for chunk in request.stream():  # in memory, never spooled to disk
            size += len(chunk)
            if size > max_bytes:
                raise HTTPException(413, f"PDF larger than {app.max_upload_mb} MB")
            chunks.append(chunk)
        data = b"".join(chunks)
        if not data.startswith(b"%PDF"):
            raise HTTPException(400, "The body is not a PDF")

        name = unquote(request.headers.get("x-filename", "invoice.pdf"))  # the page URL-encodes it
        result = await run_in_threadpool(run_in_memory, graph, cfg, data, name, **runtime)
        return {
            "status": result["status"],
            "invoice": result["invoice"],
            "steps": result["steps"],
            "problems": result["errors"] + result.get("warnings", []),
            "settings": settings,
        }

    return api


def writable_locations(paths: list[str]) -> list[str]:
    """Which of ``paths`` sit on a writable filesystem. Checks the mount flags
    (statvfs); never writes a test file."""
    seen, writable = set(), []
    for path in paths:
        if not path or path in seen or not os.path.exists(path):
            continue
        seen.add(path)
        if not os.statvfs(path).f_flag & os.ST_RDONLY:
            writable.append(path)
    return writable


def require_read_only_filesystem() -> None:
    """Refuse to start unless every place this process could write to is
    mounted read-only (in Docker: `docker run --read-only` / compose `read_only: true`)."""
    # Not tempfile.gettempdir(): it finds the temp folder by writing a test file.
    candidates = ["/", os.getcwd(), os.environ.get("TMPDIR", ""), "/tmp", "/var/tmp", os.path.expanduser("~")]
    writable = writable_locations(candidates)
    if writable:
        raise SystemExit(
            "Refusing to start: the filesystem must be read-only, but these locations are writable: "
            f"{', '.join(writable)}. Start the container with `docker run --read-only ...` "
            "or `read_only: true` in compose.yaml."
        )


def preload_libraries(cfg: PipelineConfig) -> None:
    """Import, at start-up, the libraries the nodes would otherwise import on
    first use, so that no request has to read code files."""
    import importlib

    modules = {"pymupdf"}
    if cfg.parse.engine == "llamaparse":
        modules.add("llama_cloud_services")
    providers = {cfg.dates.provider, cfg.amounts.provider}
    if "anthropic" in providers:
        modules.add("anthropic")
    if "gemini" in providers:
        modules.update({"google.genai", "google.genai.types"})
    for name in sorted(modules):
        importlib.import_module(name)


def serve(api: FastAPI, host: str, port: int) -> None:
    import uvicorn

    uvicorn.run(api, host=host, port=port)
