"""``step(name, fn, params)``: a graph node that runs ``fn`` behind our own
content-hashed cache.

Nothing about a step is registered anywhere: main.py adds it by name, and
``pipeline.graph.compile_graph`` takes the rest from the graph. A step's input
is the output of the step before it (its incoming edge; START = the PDF), its
output is stored in the state under its own name, and its number (for the
result file name) is its position among the steps.

Cache key = the step's hyperparameters + its input (the PDF's content, or the
upstream step's result). Nothing else: after changing a step's *code*, delete
its cache folder (``.cache/<name>/``) to make it run again; later steps then
run again only if its result changed.

Each step writes an *envelope* into ``state["steps"][name]``:

    {"status": "ok" | "error" | "skipped", "key": str | None,
     "cache": "hit" | "miss" | None, "result": dict | None, "error": str | None,
     "input_tokens": int, "output_tokens": int, "step": int}

and its result, in readable form, into the PDF's run folder as
``<number>_<name>.md`` (text) or ``.json``. Exceptions are caught and recorded
so one bad PDF never stops the whole run.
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
from .hashing import cache_key, canonical_json, file_sha256, params_payload, sha256_text
from .params_tracking import TrackedParams
from .runtime import get_runtime


def invoice_dir(state: dict[str, Any]) -> Path:
    return Path(state["run_dir"]) / state["company"] / Path(state["pdf_path"]).stem


class Step:
    """A cached pipeline step. ``upstream`` and ``number`` are filled in from
    the graph by ``pipeline.graph.compile_graph``."""

    def __init__(self, name: str, fn: Callable, params: Any):
        self.name, self.fn, self.params = name, fn, params
        self.__name__ = name  # LangGraph uses it as the node name
        self.upstream: str | None = None  # None = the PDF itself
        self.number = 0

    def __call__(self, state: dict[str, Any], config: RunnableConfig) -> dict[str, Any]:
        rt = get_runtime(config)
        started = time.perf_counter()
        envelope: dict[str, Any] = {
            "started_at": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),  # for the run's flow
            "status": "ok",
            "key": None,
            "cache": None,
            "result": None,
            "error": None,
            "input_tokens": 0,
            "output_tokens": 0,
            "used_params": None,  # fields the step's function read; None = unknown
            "step": self.number,
        }
        try:
            if self.upstream is None:
                if state.get("pdf_bytes") is not None:
                    source = state["pdf_bytes"]
                    pdf_hash = hashlib.sha256(source).hexdigest()
                else:
                    source = state["pdf_path"]
                    pdf_hash = file_sha256(source)
                inputs = {"pdf_sha256": pdf_hash}
            else:
                up = (state.get("steps") or {}).get(self.upstream) or {}
                if up.get("status") != "ok":
                    envelope.update(status="skipped", error=f"upstream '{self.upstream}' did not succeed")
                    return self._finish(rt, state, envelope, started)
                source = up["result"]
                # The upstream *result*, not its key: if a re-run upstream step
                # produces something different, this step runs again too.
                inputs = {"upstream_result_sha256": sha256_text(canonical_json(source))}

            key = cache_key(self.params, inputs)  # hyperparameters (prompts included) + input
            envelope["key"] = key

            stored = rt.cache.get(self.name, key)
            if stored is not None:
                envelope.update(cache="hit", result=stored["result"], used_params=stored.get("used_params"))
            else:
                tracked = TrackedParams(self.params)
                out = self.fn(source, tracked, rt)
                used = sorted(tracked.used)
                rt.cache.put(
                    self.name,
                    key,
                    {
                        "node": self.name,
                        "key": key,
                        "params": params_payload(self.params),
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
        return self._finish(rt, state, envelope, started)

    def _finish(self, rt, state, envelope, started) -> dict[str, Any]:
        envelope["seconds"] = round(time.perf_counter() - started, 4)
        if envelope["key"] and envelope["status"] == "ok" and rt.persist:
            envelope["cache_path"] = str(rt.cache.path(self.name, envelope["key"]))
            write_readable(invoice_dir(state), f"{self.number}_{self.name}", envelope["result"])
        return {"steps": {self.name: envelope}}


def step(name: str, fn: Callable, params: Any) -> Step:
    """A cached step named ``name`` running ``fn(input, params, runtime)``."""
    return Step(name, fn, params)


def write_readable(folder: Path, stem: str, result: dict[str, Any]) -> Path:
    """A step result as people want to read it: parsed text as Markdown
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
