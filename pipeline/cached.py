"""``cached(...)``: wrap a node function with our own content-hashed cache.

Each wrapped node writes an *envelope* into the state:

    {"status": "ok" | "error" | "skipped", "key": str | None,
     "cache": "hit" | "miss" | None, "result": dict | None, "error": str | None,
     "input_tokens": int, "output_tokens": int}

and its result, in readable form, into the PDF's run folder as
``<step>_<name>.md`` (text) or ``<step>_<name>.json``. Exceptions are caught and
recorded so one bad PDF never stops the whole run.
"""

from __future__ import annotations

import hashlib
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from langchain_core.runnables import RunnableConfig

from .cache import atomic_write_json
from .hashing import cache_key, file_sha256, params_payload
from .params_tracking import TrackedParams
from .runtime import get_runtime


def invoice_dir(state: dict[str, Any]) -> Path:
    return Path(state["run_dir"]) / state["company"] / Path(state["pdf_path"]).stem


def cached(
    name: str,
    fn: Callable,
    params: Any,
    *,
    version: str,
    step: int,
    output_field: str,
    upstream: str | None = None,
) -> Callable[[dict, RunnableConfig], dict]:
    """``name`` names the cache folder and result file (prefixed by ``step``, its
    position in the pipeline); ``upstream`` is the
    state field holding the envelope this node consumes (None = the PDF)."""

    def node(state: dict[str, Any], config: RunnableConfig) -> dict[str, Any]:
        rt = get_runtime(config)
        started = time.perf_counter()
        envelope: dict[str, Any] = {
            "status": "ok",
            "key": None,
            "cache": None,
            "result": None,
            "error": None,
            "input_tokens": 0,
            "output_tokens": 0,
            "used_params": None,  # fields the node function read; None = unknown
        }
        try:
            if upstream is None:
                if state.get("pdf_bytes") is not None:
                    source = state["pdf_bytes"]
                    pdf_hash = hashlib.sha256(source).hexdigest()
                else:
                    source = state["pdf_path"]
                    pdf_hash = file_sha256(source)
                inputs = {"pdf_sha256": pdf_hash, "code_version": version}
            else:
                up = state.get(upstream) or {}
                if up.get("status") != "ok":
                    envelope.update(status="skipped", error=f"upstream '{upstream}' did not succeed")
                    return _finish(rt, name, step, state, output_field, envelope, started)
                source = up["result"]
                inputs = {"upstream": up["key"], "code_version": version}

            key = cache_key(params, inputs)  # prompts are params fields, so they are in the key
            envelope["key"] = key

            stored = rt.cache.get(name, key)
            if stored is not None:
                envelope.update(
                    cache="hit", result=stored["result"], used_params=stored.get("used_params")
                )
            else:
                tracked = TrackedParams(params)
                out = fn(source, tracked, rt)
                used = sorted(tracked.used)
                rt.cache.put(
                    name,
                    key,
                    {
                        "node": name,
                        "key": key,
                        "params": params_payload(params),
                        "inputs": inputs,
                        "created_at": datetime.now(timezone.utc).isoformat(),
                        "input_tokens": out.input_tokens,
                        "output_tokens": out.output_tokens,
                        "used_params": used,
                        "result": out.result,
                    },
                )
                envelope.update(
                    cache="miss",
                    result=out.result,
                    input_tokens=out.input_tokens,
                    output_tokens=out.output_tokens,
                    used_params=used,
                )
        except Exception as exc:  # noqa: BLE001 - isolate failures per PDF
            envelope.update(
                status="error",
                result=None,
                error=f"{type(exc).__name__}: {exc}",
                traceback=traceback.format_exc(limit=5),
            )
        return _finish(rt, name, step, state, output_field, envelope, started)

    node.__name__ = f"cached_{name}"
    return node


def _finish(rt, name, step, state, output_field, envelope, started) -> dict[str, Any]:
    envelope["seconds"] = round(time.perf_counter() - started, 4)
    if envelope["key"] and envelope["status"] == "ok" and rt.persist:
        envelope["cache_path"] = str(rt.cache.path(name, envelope["key"]))
        write_readable(invoice_dir(state), f"{step}_{name}", envelope["result"])
    return {output_field: envelope}


def write_readable(folder: Path, stem: str, result: dict[str, Any]) -> Path:
    """A node result as people want to read it: parsed text as Markdown
    (one section per page), everything else as JSON."""
    folder.mkdir(parents=True, exist_ok=True)
    if isinstance(result.get("pages"), list):
        pages = result["pages"]
        body = "\n\n".join(
            f"<!-- page {i} of {len(pages)} -->\n\n{page.strip()}" for i, page in enumerate(pages, start=1)
        )
        path = folder / f"{stem}.md"
        path.write_text(body + "\n", encoding="utf-8")
        return path
    path = folder / f"{stem}.json"
    atomic_write_json(path, result)
    return path
