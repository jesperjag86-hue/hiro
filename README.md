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

Next to each `<name>.pdf` the scripts write `<name>.json`: the correct answer for that invoice (`invoice_date`, `due_date`, `currency`, `net`, `vat`, `total`), to compare with what the pipeline extracted (`values` in `handoff.json` in the run folder). The names match the fields of `InvoiceValues` in `pipeline/handoff.py`. The pipeline only reads `*.pdf`, so the answer files are never used as input. `--json-only` writes just the answer files and leaves existing PDFs alone (a regenerated PDF has new bytes, so its cached results would not be reused).

The tests generate their own copies, so they do not need `.data/`; they check the pipeline's output against these answer files.

## Accuracy (development runs)

`uv run python main.py` adds two evaluation nodes to the graph (`pipeline/evaluate.py`): `evaluate` after `handoff` in every invoice branch compares the result with `<name>.json` next to the PDF and writes `eval.json` into the invoice's run folder; `score` after all branches computes accuracy per key. The keys compared are the keys in the answer file, each against the same key in the result's `values` (in `handoff.json`); no list of keys lives in the code, so adding a key to the answer files adds it to the score. Values are compared by type: numbers within 0.01, text ignoring surrounding spaces and upper/lower case; a key missing from the result counts as wrong, and result keys the answer file does not have are listed as `not_checked` in `eval.json`. Invoices without an answer file are not scored.

The result is printed (`Accuracy: all keys right: 8/9 invoices | invoice_date 9/9 | net 8/9 | ...`), stored in `run.json` (`score`, `evaluations`) next to the hyperparameters and their hashes, and shown in `summary.md` (a `correct` column per PDF, e.g. `5/6 (wrong: net)`, and a per-key table). The Docker server builds the graph without these nodes (`build_graph(cfg)`; the CLI uses `build_graph(cfg, evaluate=True)`).

## Front end (web page)

A React + Vite app in `frontend/`: drop one or more invoice PDFs, and each gets a card with its status (ok / partial / failed), the extracted values, any problems, and the pipeline's steps (status, cache, time, tokens). Files are sent one after another; nothing is stored.

```bash
docker compose up --build -d        # page on http://localhost:8080 (PORT=... to change)
docker compose down                 # stop
```

Compose runs two containers, both with a read-only filesystem: `web` (nginx serving the built app on port 8080 and forwarding `/api/*` to the API, so the browser needs no CORS) and `api` (the pipeline, only reachable from `web`). The API's response is documented at http://localhost:8080/api/openapi.json (`InvoiceResponse`).

Development with hot reload:

```bash
make dev-api                                       # API on http://localhost:8010
make dev-web                                       # page on http://localhost:5180, /api -> :8010
npm run test                                       # Vitest + Testing Library (API calls mocked)
```

The page shows whatever keys the API returns in `values` and `steps`, so a new field in `InvoiceValues` appears without front-end changes. There is no login: for a cloud deployment, put the cloud's sign-in in front of the `web` container (e.g. Azure Container Apps authentication with Microsoft Entra ID).

## Inside Horizon (HIRO)

Horizon (the AI task board) runs this project as its invoice app, HIRO. Horizon holds no HIRO code: this project reads, keeps and shows its results, and Horizon only gets a card per result (status, one line of text and a link). Horizon builds the images from this folder and starts the same three containers as `make up` here:

| Container | What it does |
|---|---|
| `hiro-pipeline` | `POST /invoices`: reads one PDF with the settings in `hyperparams.py`; stores nothing (read-only) |
| `hiro-runs` | the run service (`runs/`, `python -m runs`): keeps the runs in its own SQLite database (`/data/runs.db`, PDFs in `/data/pdfs/`), takes PDFs from Horizon's mail handler (`POST /inbox`), reads each with `hiro-pipeline`, and reports each run to Horizon's board |
| `hiro-web` | the web page and `frontend/nginx.conf`: `/api/runs` and `/api/info` go to `hiro-runs`, every other `/api/` to `hiro-pipeline` |

**One PDF, one run, one link.** Each PDF is its own run, also when one mail brings several invoices. Its id (`hiro-20261208-1a2b3c4d`) is also the task id in Horizon, and the card links to `/runs/<run id>`:

| Path | Page |
|---|---|
| `/runs/<id>` | One run: the values, problems and steps (`InvoiceDetails`, as on the upload page), the PDF, the mail it came from, links to the other invoices from the same mail, **Store the result** (Horizon moves the card to Completed) and **Read again** (the card goes back to Running; the PDF is read with the settings in `hyperparams.py` now) |
| `/runs` | The latest runs |
| `/` | The upload page, as before (nothing stored, nothing sent to Horizon) |

There is no login: anyone who can reach the page can open runs and store results (in the cloud, put a company sign-in in front, as for the upload page). Horizon's demo mode changes nothing about reading: HIRO always uses the pipeline, so without `LLAMA_CLOUD_API_KEY` and `GEMINI_API_KEY` every invoice ends as "Could not read the PDF … Needs a manual check". Horizon's demo controls reach `hiro-runs` (`/demo/status`, `pause`, `resume`, `reset`) when `DEMO_MODE=true` and `DEMO_CONTROL_TOKEN` match.

The run service's settings are environment variables, not hyperparameters (`runs/settings.py`: `PUBLIC_URL`, `PIPELINE_URL`, `HORIZON_URL`, `HORIZON_API_KEY`, `INBOX_TOKEN`, ...). Standalone (`make up` here) it has no Horizon and no mailbox, so `/runs` stays empty.

Local development with hot reload: `make dev-api` (pipeline, :8010), `make dev-runs` (run service, :8011, data in `.runs-data/`) and `make dev-web` (page, :5180). Tests: `make test` (the run service has its own, `tests/test_runs.py`, with a fake pipeline and a fake Horizon).

## Run as a service (Docker)

```bash
docker compose up --build -d          # web page + API on http://localhost:8080, keys from .env
curl --data-binary @invoice.pdf -H "Content-Type: application/pdf" http://localhost:8080/api/invoices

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

Which LLM a step uses is set per step in `hyperparams.py`: `provider="gemini"` or `"anthropic"`, and `model`. Both providers get the same system prompt and prompt and must return the same JSON shape (validated with the same Pydantic models), so results are interchangeable. The provider is part of the cache key. Not needed after `ant auth login`.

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

## When does a step run again? (cache)

Each step's result is cached in `.cache/<step>/<key>/result.json`. The key is made of exactly two things:

1. **The step's hyperparameters**: its class in `hyperparams.py` (`ParseParams`, `DateParams`, `AmountParams`), prompts and model included.
2. **Its input**: the PDF's content for `parse` (so a renamed PDF is still a hit), and the `parse` result (the parsed text) for `dates` and `amounts`.

So a step runs again when one of its settings changes or when its input changes. Changing only `AmountParams` re-runs only `amounts`; changing a `ParseParams` setting re-runs `parse`, and `dates`/`amounts` run again only if the parsed text actually came out different. Otherwise its result is loaded from the cache, so no LlamaParse credits or LLM calls are spent.

**The step's code is not part of the key.** After you change a step's code (in `pipeline/nodes/` or anything it uses) without changing a setting, the old cached results are still used. Delete that step's cache folder to make it run again:

```bash
rm -rf .cache/dates        # re-run only the dates step
rm -rf .cache/parse        # re-run parsing (LlamaParse credits!); dates/amounts re-run only if the text changed
rm -rf .cache              # re-run everything
```

## Steps

Steps are declared only in `main.py`, with `step(name, function, cfg.<name>)`; there is no other list of them. The name must match a hyperparameter section in `PipelineConfig` (checked when the graph is built). A step's input is the output of the step before it in the graph (`START` = the PDF), and its number in the run folder (`1_parse.md`, `2_dates.json`, …) is the order in which `main.py` adds it.

## Hyperparameters

All of them live in `hyperparams.py` in the root folder: one frozen class per step (`ParseParams`, `DateParams`, `AmountParams`) with its values as defaults, plus `RunSettings`, grouped in `PipelineConfig`. There is one configuration: `PipelineConfig()`, i.e. the class defaults; change a value by editing its default. Each section belongs to the step of the same name in `main.py`; a section without a step, or a step without a section, fails when the graph is built.

Node functions receive their params through a proxy that records which fields they read. After a run, fields no node read are printed as `WARN unused params: ...` and stored in `run.json` under `params_check` (with `--strict` the run exits 2). For example, setting a LlamaParse-only option (`result_type`) while parsing with `engine="pymupdf"` gets flagged, since it has no effect there.

## Not done yet (open questions in the plan)

- Parser engines other than PyMuPDF, and OCR for scanned invoices.
- The real downstream agent: `run_pipeline(downstream=...)` takes any callable that receives the validated payload; today the CLI only writes `handoff.json`.
- Process pool for CPU-heavy parsing.

## Code style

No module-level values: constants, styles and tables live in frozen dataclasses with defaults (`AppSettings` in `pipeline/app.py`, `DateRules`/`AmountRules` in the nodes, `GraphImageStyle`, `InvoicePageStyle`) and are passed in as arguments.
