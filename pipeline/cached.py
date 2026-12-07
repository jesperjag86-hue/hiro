"""``cached(...)``: wrap a node function with our own content-hashed cache.

Each wrapped node writes an *envelope* into the state:

    {"status": "ok" | "error" | "skipped", "key": str | None,
     "cache": "hit" | "miss" | None, "result": dict | None, "error": str | None,
     "input_tokens": int, "output_tokens": int}

and a small pointer file into the run folder. Exceptions are caught and
recorded so one bad PDF never stops the whole run.
"""

from __future__ import annotations

import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from langchain_core.runnables import RunnableConfig

from .cache import atomic_write_json
from .hashing import cache_key, file_sha256, params_payload
from .runtime import get_runtime, load_prompt


def invoice_dir(state: dict[str, Any]) -> Path:
    return Path(state["run_dir"]) / state["company"] / Path(state["pdf_path"]).stem


def cached(
    name: str,
    fn: Callable,
    params: Any,
    *,
    output_field: str,
    upstream: str | None = None,
) -> Callable[[dict, RunnableConfig], dict]:
    """``name`` names the cache folder and pointer file; ``upstream`` is the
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
        }
        try:
            if upstream is None:
                source = state["pdf_path"]
                inputs = {"pdf_sha256": file_sha256(source)}
            else:
                up = state.get(upstream) or {}
                if up.get("status") != "ok":
                    envelope.update(status="skipped", error=f"upstream '{upstream}' did not succeed")
                    return _finish(rt, name, state, output_field, envelope, started)
                source = up["result"]
                inputs = {"upstream": up["key"]}

            prompt_text = None
            if getattr(params, "method", "llm") == "llm" and getattr(params, "prompt_id", None):
                prompt_text = load_prompt(params.prompt_id)

            key = cache_key(params, inputs, prompt_text)
            envelope["key"] = key

            stored = rt.cache.get(name, key)
            if stored is not None:
                envelope.update(cache="hit", result=stored["result"])
            else:
                out = fn(source, params, rt)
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
                        "result": out.result,
                    },
                )
                envelope.update(
                    cache="miss",
                    result=out.result,
                    input_tokens=out.input_tokens,
                    output_tokens=out.output_tokens,
                )
        except Exception as exc:  # noqa: BLE001 - isolate failures per PDF
            envelope.update(
                status="error",
                result=None,
                error=f"{type(exc).__name__}: {exc}",
                traceback=traceback.format_exc(limit=5),
            )
        return _finish(rt, name, state, output_field, envelope, started)

    node.__name__ = f"cached_{name}"
    return node


def _finish(rt, name, state, output_field, envelope, started) -> dict[str, Any]:
    envelope["seconds"] = round(time.perf_counter() - started, 4)
    pointer = {k: v for k, v in envelope.items() if k != "result"}
    pointer["node"] = name
    if envelope["key"] and envelope["status"] == "ok":
        pointer["cache_path"] = str(rt.cache.path(name, envelope["key"]))
    atomic_write_json(invoice_dir(state) / f"{name}.json", pointer)
    return {output_field: envelope}
