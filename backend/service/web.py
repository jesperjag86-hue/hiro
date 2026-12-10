"""The web page, served by the service itself (WEB_DIR: the built frontend, /app/web in the image).

One container for the service and its page, on one address, so the browser needs no CORS:
    /api/<the service's own routes>   answered by the service (registered before this)
    /api/<anything else>              forwarded to the pipeline API without the /api prefix
                                      (the upload page: POST /api/invoices -> pipeline /invoices)
    /assets/...                       the page's files, cached for a year (their names change
                                      with every build)
    everything else                   a file of the page if there is one, else index.html
                                      (the single page: /, /runs, /runs/<id>, ...)

Without WEB_DIR (locally with `make dev`: Vite serves the page and forwards /api itself)
nothing is added.
"""

from __future__ import annotations

import urllib.error
import urllib.request
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, Response
from starlette.concurrency import run_in_threadpool

# Headers passed on in both directions; the rest (hop-by-hop, host) are left out.
REQUEST_HEADERS = ("content-type", "accept")
RESPONSE_HEADERS = ("content-type", "content-disposition", "cache-control")
METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE"]


def forward(url: str, method: str, body: bytes, headers: dict[str, str], timeout: float) -> Response:
    """One request to the pipeline; its answer (errors included) goes back to the browser as is."""
    request = urllib.request.Request(url, data=body or None, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as answer:
            status, content, got = answer.status, answer.read(), answer.headers
    except urllib.error.HTTPError as error:
        status, content, got = error.code, error.read(), error.headers
    except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
        raise HTTPException(502, f"The pipeline did not answer: {getattr(error, 'reason', error)}") from None
    passed = {k: v for k in RESPONSE_HEADERS if (v := got.get(k))}
    return Response(content, status_code=status, headers=passed)


def add_web(api: FastAPI, *, web_dir: str, pipeline_url: str, timeout: float, max_body_mb: float) -> None:
    """Call last, after every other route: these routes catch whatever is left."""
    if not web_dir:
        return
    root = Path(web_dir).resolve()
    index = root / "index.html"
    if not index.is_file():
        raise RuntimeError(f"WEB_DIR={web_dir} has no index.html: build the frontend first")
    max_bytes = int(max_body_mb * 1024 * 1024)
    base = pipeline_url.rstrip("/")

    @api.api_route("/api/{path:path}", methods=METHODS, include_in_schema=False)
    async def to_pipeline(path: str, request: Request) -> Response:
        if int(request.headers.get("content-length") or 0) > max_bytes:
            raise HTTPException(413, f"More than {max_body_mb:g} MB")
        body = await request.body()
        if len(body) > max_bytes:
            raise HTTPException(413, f"More than {max_body_mb:g} MB")
        url = f"{base}/{path}" + (f"?{request.url.query}" if request.url.query else "")
        headers = {k: v for k in REQUEST_HEADERS if (v := request.headers.get(k))}
        return await run_in_threadpool(forward, url, request.method, body, headers, timeout)

    @api.get("/{path:path}", include_in_schema=False)
    def page(path: str) -> FileResponse:
        file = (root / path).resolve()
        if path and file.is_file() and file.is_relative_to(root):
            cache = "public, max-age=31536000, immutable" if path.startswith("assets/") else "no-cache"
            return FileResponse(file, headers={"Cache-Control": cache})
        return FileResponse(index, headers={"Cache-Control": "no-cache"})
