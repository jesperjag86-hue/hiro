# Invoice pipeline

Parses invoice PDFs, extracts invoice/due dates and net/VAT/total, and hands each result to a downstream LLM agent. Built on LangGraph: one branch per PDF (via `Send`), every node result cached on disk under a hash of its hyperparameters and inputs.

See `Plan Coding agent for an AI app dev and deploy pipeline.md` for the design.

## Quick start

```bash
uv sync
uv run pytest
uv run python main.py                        # LlamaParse + Gemini (LLAMA_CLOUD_API_KEY and GEMINI_API_KEY in .env)
uv run python main.py --strict               # exit 2 if any hyperparameter went unused
```

Run it twice: the second run is 100% cache hits and makes no LlamaParse or LLM calls. Tests never call an API: they parse locally and use fakes.

## Sample invoices

`.data/` is not in the repository. To create the 9 synthetic (fictional) sample invoices:

```bash
uv run python -m dummy_data               # all 9 into .data/ (3 simple, 6 realistic-looking)
uv run python -m dummy_data --json-only   # only the answer files, existing PDFs untouched
```

Everything that creates dummy data lives in `dummy_data/` (`basic.py`, `realistic.py`, `answers.py`); it is not part of the pipeline and not in the Docker image.

Next to each `<name>.pdf` the scripts write `<name>.json`: the correct answer for that invoice (`invoice_date`, `due_date`, `currency`, `net`, `vat`, `total`), to compare with what the pipeline extracted (`3_amounts.json`, `2_dates.json` or `handoff.json` in the run folder). The pipeline only reads `*.pdf`, so the answer files are never used as input. `--json-only` writes just the answer files and leaves existing PDFs alone (a regenerated PDF has new bytes, so its cached results would not be reused).

The tests generate their own copies, so they do not need `.data/`; they check the pipeline's output against these answer files.

## Accuracy (development runs)

`uv run python main.py` adds two evaluation nodes to the graph (`pipeline/evaluate.py`): `evaluate` after `handoff` in every invoice branch compares the result with `<name>.json` next to the PDF and writes `eval.json` into the invoice's run folder; `score` after all branches computes accuracy per key. Dates and currency must match exactly (currency ignoring case), amounts within 0.01; a missing value counts as wrong. Invoices without an answer file are not scored.

The result is printed (`Accuracy: all keys right: 8/9 invoices | invoice_date 9/9 | net 8/9 | ...`), stored in `run.json` (`score`, `evaluations`) next to the hyperparameters and their hashes, and shown in `summary.md` (a `correct` column per PDF, e.g. `5/6 (wrong: net)`, and a per-key table). The Docker server builds the graph without these nodes (`build_graph(cfg)`; the CLI uses `build_graph(cfg, evaluate=True)`).

## Run as a service (Docker)

```bash
docker compose up --build -d          # API on http://localhost:8080 (PORT=... to change), keys from .env
curl --data-binary @invoice.pdf -H "Content-Type: application/pdf" http://localhost:8080/invoices

# or without compose (--read-only is required, see below)
docker build -t invoice-pipeline .
docker run --read-only -p 8080:8000 --env-file .env invoice-pipeline
```

`POST /invoices` takes the PDF as the raw request body (`Content-Type: application/pdf`; multipart forms are refused with 415) and returns the extracted invoice, each step's status, and any problems. `GET /health` reports the config in use.

- **No files are read or written while a request is handled.** The body is kept in memory (multipart uploads would be spooled to a temp file above 1 MB, so they are not accepted), the PDF is parsed from its bytes, there is no run folder and no cache, and the libraries are imported at start-up. A test records every Python-level file access during requests and requires none. The container's filesystem is read-only, with no writable `/tmp`, and this is enforced: the image starts the server with `--require-read-only`, which checks the mount flags of `/`, the working directory, the temp folders and the home directory and refuses to start if any is writable (`docker run` without `--read-only` exits with a message saying so). The container user owns no files and has no home directory.
- API keys come only from environment variables in server mode (compose passes them from `.env`); the server never reads `.env` itself. Locally: `uv run --env-file .env python main.py --serve`.
- The same PDF sent twice is parsed twice (and costs LlamaParse credits twice), since nothing is cached.
- Bodies over 25 MB or that are not PDFs are refused (413 / 400).
- The service uses the configuration in `hyperparams.py`; rebuild the image after changing it.
- Keys are never baked into the image (`.dockerignore` excludes `.env`, invoices and outputs).
- The CLI (`uv run python main.py`) still reads `.env`, writes readable run folders and uses the cache.

## API keys (.env)

Put keys in `.env` in the project root (gitignored; `.env.example` is the template). `main.py` loads it at start; empty values are ignored and variables already set in your shell win.

- `LLAMA_CLOUD_API_KEY`: for `parse.engine="llamaparse"` (the default). LlamaParse uploads each PDF to LlamaCloud; results are cached, so a PDF is only sent again when its content or the parse settings change.
  Parsing uses the cheapest tier, `tier="fast"` (1 credit = about $0.0015 per page, no AI model, fine for PDFs with a text layer). For scanned or complex layouts set `tier="cost_effective"` (3 credits) or higher in `ParseParams`.
- `LLAMA_CLOUD_BASE_URL`: the LlamaCloud region. Leave empty for US keys; EU keys need `https://api.cloud.eu.llamaindex.ai` (otherwise: "Invalid API Key. Please check your region").
- `GEMINI_API_KEY`: every LLM call uses the Gemini API, one free-tier model per step: dates on Gemma 4 31B (`gemma-4-31b-it`, 14,400 requests/day), amounts on `gemini-3.5-flash-lite` (500/day), so up to 500 PDFs a day. Check the exact model IDs your key can use with `uv run python -m scripts.list_gemini_models`. Gemma models get the system prompt and the JSON format inside the message, and the JSON is read from the reply. Get a key at https://aistudio.google.com/apikey. If `GOOGLE_API_KEY` is also set, the Gemini SDK uses that one.
- `ANTHROPIC_API_KEY`: only if you switch a step to `provider="anthropic"`.

**Gemini free tier.** A key from a Google project without billing is on the free tier: no cost, but rate-limited per project (your limits: https://aistudio.google.com/rate-limit). `RunSettings.llm_requests_per_minute` sets a limit per model (Gemma 10, because its 16K tokens/minute binds before its 30 requests/minute; Flash Lite 15), the server shares these limits across all requests, and the SDK retries `429` responses with growing waits (`llm_retries`). Daily limits still apply: once reached, steps fail until the quota resets (midnight Pacific). Per Google's terms, free-tier prompts and responses may be used to improve Google's products and read by human reviewers, and Google asks not to send confidential or personal data; services offered to users in the EEA, Switzerland or the UK must use the paid tier. Use the free tier for the synthetic samples; use a paid key for real invoices.

Which LLM a step uses is set per step in `hyperparams.py`: `method="llm"`, `provider="gemini"` or `"anthropic"`, and `model`. Both providers get the same system prompt and prompt and must return the same JSON shape (validated with the same Pydantic models), so results are interchangeable. The provider is part of the cache key. Not needed after `ant auth login`.

## Layout

```
.data/<company>/*.pdf (+ *.json answers)    input (not in the repository; see "Sample invoices")
.run/<timestamp>/                           one folder per run: open this to see results
  summary.md, summary.csv                   one row per PDF: dates, amounts, status, cache hit/miss, problems
  graph.png (graph.mmd, graph.json)         the graph used by this run
  run.json                                  hyperparameters + hashes, git commit, times, full results
  <company>/<invoice>/
    1_parse.md                              the parsed text (what LlamaParse / PyMuPDF returned)
    2_dates.json                            {"invoice_date": ..., "due_date": ...}
    3_amounts.json                          {"currency": ..., "net": ..., "vat": ..., "total": ...}
    handoff.json                            the payload sent to the downstream agent
    nodes.json                              per step: status, cache hit/miss, timing, error
    eval.json                               development runs: each key, expected vs got, correct?
.cache/<node>/<key>/result.json             reuse store (never needs opening): a step with the same
                                            input and settings is loaded from here instead of re-run
```

## Cache key

`sha256(canonical_json({class name + fields, inputs, prompt text}))[:16]`, where inputs are the PDF's SHA-256 for the parser and the upstream key for the extractors. Changing the parser invalidates everything; changing only the amount extractor reuses parse and dates.

## Extraction methods

`dates.method` / `amounts.method` is `rules` (regex, offline) or `llm` (Claude via `messages.parse` with a Pydantic schema).

## Hyperparameters

All of them live in `hyperparams.py` in the root folder: one frozen class per node (`ParseParams`, `DateParams`, `AmountParams`) with its values as defaults, plus `RunSettings`, grouped in `PipelineConfig`. There is one configuration: `PipelineConfig()`, i.e. the class defaults; change a value by editing its default. A step can use regex extraction instead of the LLM with `method="rules"` (then set `provider`, `model` and the prompts to `None`, or they are reported as unused). Each params section is tied to a node in `pipeline/graph.py` (`invoice_nodes()`); a section without a node, or a node without a section, fails when the graph is built.

Node functions receive their params through a proxy that records which fields they read. After a run, fields no node read are printed as `WARN unused params: ...` and stored in `run.json` under `params_check` (with `--strict` the run exits 2). For example, setting `model` on a `rules` config gets flagged, since it has no effect there. Each node's code version lives on its `NodeSpec` in `pipeline/graph.py` and is part of the cache key; bump it when the node's code changes.

## Not done yet (open questions in the plan)

- Parser engines other than PyMuPDF, and OCR for scanned invoices.
- The real downstream agent: `run_pipeline(downstream=...)` takes any callable that receives the validated payload; today the CLI only writes `handoff.json`.
- Process pool for CPU-heavy parsing.

## Code style

No module-level values: constants, styles and tables live in frozen dataclasses with defaults (`AppSettings` in `pipeline/app.py`, `DateRules`/`AmountRules` in the nodes, `GraphImageStyle`, `InvoicePageStyle`) and are passed in as arguments.
