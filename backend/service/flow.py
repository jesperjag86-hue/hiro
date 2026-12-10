"""The flow of one run through the system, for Horizon's "Show the flow" button
(GET /api/runs/<id>/flow): what happened to it here, in time order.

    mail       the mail's date, as the mail handler read it
    received   the run arrived from the mail handler (POST /inbox)
    read       a read started (Read again starts another one)
    step       a pipeline step without an LLM call (parsing, a check, the cache)
    llm        a pipeline step that called a language model: provider, model, tokens
    ready      a read finished, with its result line or why it failed
    correction an employee corrected a value
    stored     an employee stored the result

Built from what the run service already keeps: the run, every read with its settings
(hyperparams.py as used) and the pipeline's answer (each step: when it started, how long it
took, cache hit or miss, tokens), and the corrections. Nothing is stored for the flow itself.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from database import Run


def when(value: Any) -> datetime | None:
    """An ISO 8601 time as an aware datetime (UTC if it has no zone), or None."""
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def short(value: Any, limit: int = 160) -> str:
    text = " ".join(str(value).split()) if value is not None else "—"
    return text if len(text) <= limit else text[: limit - 1] + "…"


def step_event(name: str, step: dict[str, Any], params: dict[str, Any], fallback: datetime | None) -> dict[str, Any]:
    """One pipeline step: did it call a language model (which, how many tokens), use the cache,
    or run without AI."""
    at = when(step.get("started_at")) or fallback
    provider, model = params.get("provider"), params.get("model")
    tokens_in, tokens_out = step.get("input_tokens") or 0, step.get("output_tokens") or 0
    status, error = step.get("status"), step.get("error")
    event: dict[str, Any] = {"at": at, "kind": "step", "title": name, "detail": None, "seconds": step.get("seconds"),
                             "llm": None}
    if status == "skipped":
        event.update(title=f"{name}: skipped", detail=error)
    elif provider and provider not in ("rules",) and step.get("cache") == "hit":
        event.update(title=f"{name}: from the cache, no LLM call", detail=f"{provider} {model}")
    elif provider and provider not in ("rules",):
        event.update(kind="llm", llm={"provider": provider, "model": model, "input_tokens": tokens_in,
                                      "output_tokens": tokens_out})
        if status == "ok":
            event.update(title=f"{name}: LLM call to {provider} ({model})",
                         detail=f"{tokens_in:,} tokens in, {tokens_out:,} tokens out")
        else:
            event.update(title=f"{name}: LLM call to {provider} ({model}) failed", detail=short(error))
    elif provider == "rules":
        event.update(title=f"{name}: answered by rules, no LLM call")
    else:
        engine = params.get("engine")
        how = {"llamaparse": "LlamaParse (LlamaCloud)", "pymupdf": "PyMuPDF, locally"}.get(engine or "", "")
        event.update(title=f"{name}{': ' + how if how else ''}", detail=short(error) if status == "error" else None)
        if status == "error":
            event["title"] += " failed"
    return event


def build_flow(app: str, run: Run, reads: list[dict[str, Any]], times: dict[str, Any],
               stored_label: str = "Stored") -> dict[str, Any]:
    """`times`: RunStore.flow_times (arrival, storing and corrections to the millisecond)."""
    events: list[dict[str, Any]] = []
    source = run.source or {}
    if source.get("received_at"):
        events.append({"at": when(source["received_at"]), "kind": "mail", "title": "The mail is dated",
                       "detail": short(f"from {source.get('from') or 'an unknown sender'}: {source.get('subject') or ''}")})
    events.append({"at": when(times.get("created_at") or run.created_at), "kind": "received", "title": f"{app} received it from the mail handler",
                   "detail": short(run.title)})
    for read in reads:
        started = when(read["started_at"])
        number = read["number"]
        events.append({"at": started, "kind": "read", "title": "Read started" if number == 1 else f"Read {number} started (read again)",
                       "detail": f"settings {read['settings_hash']} (hyperparams.py)" if read.get("settings_hash") else None})
        settings = read.get("settings") or {}
        steps = ((read.get("answer") or {}).get("steps") or {})
        for name, step in steps.items():
            if isinstance(step, dict):
                events.append(step_event(name, step, settings.get(name) or {}, started))
        if read.get("finished_at"):
            summary = (read.get("result") or {}).get("summary")
            outcome = "failed" if read.get("error") else (read.get("outcome") or "done")
            events.append({"at": when(read["finished_at"]), "kind": "ready", "title": f"Read {number} finished: {outcome}",
                           "detail": short(summary or read.get("error"))})
    for c in times.get("corrections") or []:
        events.append({"at": when(c.get("corrected_at")), "kind": "correction",
                       "title": f"{c.get('field')} corrected by {c.get('corrected_by') or 'someone'}",
                       "detail": f"{short(c.get('read_value'), 70)} → {short(c.get('new_value'), 70)}"})
    if run.stored_at:
        events.append({"at": when(times.get("stored_at") or run.stored_at), "kind": "stored",
                       "title": f"{stored_label}{' by ' + run.stored_by if run.stored_by else ''}", "detail": None})
    dated = [e for e in events if e["at"] is not None]
    dated.sort(key=lambda e: e["at"])
    return {
        "app": app,
        "run_id": run.id,
        "title": run.title,
        "status": run.status,
        "events": [{**{k: v for k, v in e.items() if v is not None}, "at": e["at"].isoformat(timespec="milliseconds")}
                   for e in dated],
    }
