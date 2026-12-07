# Invoice pipeline

Parses invoice PDFs, extracts invoice/due dates and net/VAT/total, and hands each result to a downstream LLM agent. Built on LangGraph: one branch per PDF (via `Send`), every node result cached on disk under a hash of its hyperparameters and inputs.

See `Plan Coding agent for an AI app dev and deploy pipeline.md` for the design.

## Quick start

```bash
uv sync
uv run pytest
uv run python -m pipeline.run                          # rule-based, offline (configs/default.yaml)
uv run python -m pipeline.run --config configs/llm.yaml  # Claude extraction (needs ANTHROPIC_API_KEY or `ant auth login`)
```

Run it twice: the second run is 100% cache hits and makes no LLM calls.

## Layout

```
.data/<company>/*.pdf          input (only synthetic samples are tracked)
.run/<timestamp>/run.json      hyperparameters + hashes, git commit, times, summary
.run/<timestamp>/<company>/<invoice>/{parse,dates,amounts}.json   cache pointers (hit/miss)
.run/<timestamp>/<company>/<invoice>/handoff.json                 payload sent downstream
.cache/<node>/<key>/result.json                                    node results
pipeline/hyperparams.py   ParseParams, DateParams, AmountParams, YAML loading
pipeline/hashing.py       canonical JSON and cache keys
pipeline/cached.py        cached(...) wrapper: lookup, atomic store, per-PDF error capture
pipeline/nodes/           parse.py, dates.py, amounts.py
pipeline/graph.py         inner per-invoice graph and outer fan-out graph
pipeline/runner.py        run folder, run.json, parallel invocation
pipeline/handoff.py       HandoffPayload (schema in schemas/handoff.schema.json)
```

## Cache key

`sha256(canonical_json({class name + fields, inputs, prompt text}))[:16]`, where inputs are the PDF's SHA-256 for the parser and the upstream key for the extractors. Changing the parser invalidates everything; changing only the amount extractor reuses parse and dates.

## Extraction methods

`dates.method` / `amounts.method` is `rules` (regex, offline) or `llm` (Claude via `messages.parse` with a Pydantic schema). The `temperature` fields are part of the cache key only; the current Messages API rejects sampling parameters, so they are not sent.

## Not done yet (open questions in the plan)

- Parser engines other than PyMuPDF, and OCR for scanned invoices.
- The real downstream agent: `run_pipeline(downstream=...)` takes any callable that receives the validated payload; today the CLI only writes `handoff.json`.
- Process pool for CPU-heavy parsing.
