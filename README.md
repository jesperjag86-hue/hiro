# Invoice pipeline

Parses invoice PDFs, extracts invoice/due dates and net/VAT/total and, on insurance premium invoices, every policy line with a check that the lines add up, and hands each result to a downstream LLM agent. Built on LangGraph: one branch per PDF (via `Send`), every node result cached on disk under a hash of its hyperparameters and inputs.

See `Plan Coding agent for an AI app dev and deploy pipeline.md` for the design.

## Layout

Like Horizon's: one folder per part, and only what you edit most in the root.

```
README.md  Makefile  CLAUDE.md
hyperparams.py      every setting of the pipeline (models, prompts, rules): edit here
backend/            the Python: main.py (the graph), pipeline/ (reads one PDF), dummy_data/, tests/,
                      service/ (the API and background loop), integrations/ (Horizon, HIPPO, the pipeline API),
                      invoices/ (checks, corrections, premiums, letters, storing), database/ (tables,
                      migrations, the run_results view, the queries),
                    pyproject.toml, Dockerfile (built from the root: docker build -f backend/Dockerfile .)
frontend/           the web page
deploy/docker/      compose.yaml, and .env with the keys (copy .env.example)

```

`make` runs everything from the right folder; Python runs in `backend/` with the root on its path,
so `import hyperparams` finds `hyperparams.py`. Data, runs and the cache are in `backend/.data`,
`backend/.run` and `backend/.cache`.

## Quick start

```bash
make install
make test-py
make run                        # LlamaParse + Groq (LLAMA_CLOUD_API_KEY and GROQ_API_KEY in .env)
make run ARGS=--strict               # exit 2 if any hyperparameter went unused
```

Run it twice: the second run is 100% cache hits and makes no LlamaParse or LLM calls. Tests never call an API: they parse locally and use fakes.

## Sample invoices

`.data/` is not in the repository. To create the 12 synthetic (fictional) sample invoices:

```bash
make samples               # all 12 into .data/ (3 simple, 6 realistic-looking, 3 insurance)
make samples ARGS=--json-only   # only the answer files, existing PDFs untouched
```

Everything that creates dummy data lives in `dummy_data/` (`basic.py`, `realistic.py`, `insurance.py`, `answers.py`); it is not part of the pipeline and not in the Docker image.

Next to each `<name>.pdf` the scripts write `<name>.json`: the correct answer for that invoice (`invoice_date`, `due_date`, `currency`, `net`, `vat`, `total`), to compare with what the pipeline extracted (`values` in `handoff.json` in the run folder). The names match the fields of `InvoiceValues` in `pipeline/handoff.py`. The pipeline only reads `*.pdf`, so the answer files are never used as input. `--json-only` writes just the answer files and leaves existing PDFs alone (a regenerated PDF has new bytes, so its cached results would not be reused).

The tests generate their own copies, so they do not need `.data/`; they check the pipeline's output against these answer files.

## Insurance premium invoices: every line, and does it add up?

For an insurance broker: an insurer's premium invoice to a business client, with one line per policy. Two steps after `parse` (`main.py`):

- **`lines`** (LLM, `pipeline/nodes/lines.py`, `LineParams`): the insurer (`issuer`), the policyholder (`customer`), `invoice_number`, `payment_reference` and `payment_account`, and every line: `cover` (in English whatever the language: building, contents, motor, liability, business_interruption, cargo, workers_compensation, cyber, …, fee, discount), `description`, `policy_number`, `insured_object`, `period_start`/`period_end`, `premium`, `tax`, `amount`. The payment date is `due_date` (the `dates` step).
- **`check`** (no LLM, `pipeline/nodes/check.py`, `CheckParams.tolerance`): per line `premium + tax = amount` (`calculated`, `line_ok`); then the sum of the lines (plus any tax added below them) against the total printed on the invoice: `lines_total`, `difference`, and **`adds_up`**: true, false (with a warning saying what does not add up), or empty when there is nothing to check.

The web page shows the lines with their calculation and **a lamp: green when everything adds up, red when not** (on a run, on the upload page, and in the runs list). On an invoice without lines these values are left out, so it looks as before.

Three sample invoices (`dummy_data/insurance.py`), issued by real insurers so the premium index (below) can check them; everything else on them (addresses, numbers, policyholders, amounts) is made up: Tryg Forsikring A/S (Danish, DKK: building, contents, 3 vehicles, liability, workers' compensation, a bundle discount, a fee), Länsförsäkringar AB (Swedish, SEK: property, 3 vehicles, cargo, liability, business interruption, a discount, a fee) and Aviva Insurance Limited (English, GBP: 2 buildings, contents, business interruption, liability, motor fleet, cyber, a mid-term credit, a fee).

### The premium index: did each premium rise within the insurer's indexation?

HIRO keeps a table of insurers with **how much a premium may rise from 2026 to 2027** (a range: lowest and highest increase in percent), and **last year's premium for each policy**. When a premium invoice is read, the run service (`invoices/premiums.py`) compares every policy line with last year's premium for the same insurer and policy number:

- **green**: the increase lies within the insurer's range; **red**: it does not (above or below). Fees, discounts and lines without a policy number are not checked.
- The invoice is green when every checked policy is within, red when one is not. Red adds "*n* premiums rose outside *insurer*'s index. Needs a manual check." to the card's line in Horizon.
- The insurer is found by its name on the invoice (`issuer`), as whole words, so "Tryg" is not "Trygg-Hansa". An insurer or policy that is not in the tables is not checked, and the page says why.

The run page shows the overall lamp and, per line, the 2026 premium and the increase with a lamp; the runs list has an **Index** column; **`/premiums`** lists the insurers' ranges and last year's premiums. The check is stored with the read (`result.premium_check`), so it shows what was known at the time; **Read again** checks again against the tables now.

The insurers (Tryg, Topdanmark, Codan, Alm. Brand, Gjensidige, If, Länsförsäkringar, Folksam, Trygg-Hansa, Aviva, AXA, Allianz, Zurich, RSA, Hiscox) start with **example ranges, not their published indexation**: set the real figures from each insurer's renewal or indexation notice on the `/premiums` page (or in the `insurers` table) (`PremiumIndexDefaults` in `invoices/premiums.py` only fills a new database, and never changes a row that is there). In demo mode the run service stores the sample invoices' 2026 premiums (`last_year_premiums()` in `dummy_data/insurance.py`): Tryg and Aviva rose within their range (green), one of Länsförsäkringar's trucks rose 12 % (red).

First real run (LlamaParse fast tier, Gemini Flash Lite): every amount, date, policy number, cover, period and payment detail right, and all three add up. Two text details differ: the UK policyholder's name, which the fast parser mixes with the block next to it, and on the Swedish invoice whether "lastbil" belongs to the cover or to the vehicle.

## Before and when storing: corrections, letters, and the index that fills itself

HIRO has no login: **Your name** at the top of each page says who is working (a link from Horizon fills it in from `?demo_user=`). It goes with every change below, and with **Store** (Horizon's card then says who completed it).

- **Correct values** (run page, while the result is ready to store): every value and, per line, policy number, premium, tax and amount. A correction never changes the read: it is its own row (`corrections`: the value read, the new value, who, when), and the page, the premium index check and Horizon's card use the values with the corrections on top. The lines' sums are worked out again. **Read again** starts from a new read. The runs page shows the **accuracy per field**: of the stored invoices, how many needed a correction of that value (`GET /api/accuracy`).
- **Letter to the policyholder** (run page, when the index lamp is red): a draft in the insurer's language (Danish, Swedish, else English) naming each policy that rose outside the index, last year's and this year's premium and the increase, and that the broker is taking it up with the insurer. The employee edits it, sends it from their own mail program (**Copy** or **Open in mail program**) and presses **Mark as sent**; HIRO keeps the text as sent (`customer_letters`). HIRO never mails a customer by itself. The draft is a template (`invoices/letters.py`), not an LLM.
- **The index fills itself**: storing a premium invoice keeps its premiums (as corrected) as "last year's premium" for the year it covers, so next year's invoice is checked against them (`last_year_premiums`, with the run in `source_run_id`).
- **Editing the index** (`/premiums`): change an insurer's range, add an insurer, add, change or delete a premium. Every change, here or from a stored invoice, is in **Changes** (`premium_changes`: what, old and new value, who, when, from where).

## The checks of every invoice

After each read the service checks the invoice (`backend/invoices/checks/`); the run page shows a **Checks** panel with a lamp per check (green ok, red needs a person, amber look at it, grey not checked, with why), the runs list a **Checks** and a **Due** column, and the line on Horizon's card says what needs a person. Corrections are checked again.

**Where each check is calculated.** One file per check, named after it, in `backend/invoices/checks/`; the run page shows the file and function under each check.

| On the run page | File | Function |
|---|---|---|
| Duplicate | `backend/invoices/checks/duplicate.py` | `check_duplicate` |
| Payment account | `backend/invoices/checks/payment.py` | `check_payment` |
| Policy in HIPPO | `backend/invoices/checks/policy.py` | `check_policy` |
| Tax | `backend/invoices/checks/tax.py` | `check_tax` |
| Commission | `backend/invoices/checks/commission.py` | `check_commission` |
| Policies since last year | `backend/invoices/checks/policies.py` | `check_policies` |
| Payment date | `backend/invoices/checks/due.py` | `check_due` |
| The lines add up | `backend/pipeline/nodes/check.py` | `check_lines` |
| Premium index | `backend/invoices/premiums.py` | `check_premiums` |

The rules they share (tax rates, commission rates, known payment accounts, tolerances) are in `backend/invoices/checks/rules.py` (`RulesDefaults`) and, as edited, on the `/rules` page. The list the page takes its labels from is `CHECKS` in `backend/invoices/checks/__init__.py`: a new check is a new file there plus a line in `CHECKS`.

| Check | What | Rules (on the `/rules` page) |
|---|---|---|
| Duplicate | the same PDF, or the same insurer and invoice number, in another run | — |
| Payment account | the account on the invoice is one of the insurer's known accounts; red: possible invoice fraud, verify by phone before paying | `payment_accounts` |
| Policy in HIPPO | each line's premium, period and currency against the policy HIPPO stored (looked up by policy number, `GET /api/records` on HIPPO, `HIPPO_URL`) | — |
| Tax | each line's tax against the country's rate for its cover (the insurer's country, else the currency's) | `tax_rules` |
| Commission | the broker's expected commission per line; compared with a commission line on the invoice (kurtage, provision, commission, brokerage) when there is one | `commission_rates` |
| Policies since last year | policies billed to the same policyholder last year that are not on this invoice, and new ones | `last_year_premiums` |
| Payment date | due within `DUE_WARNING_DAYS` (7) or overdue while not stored: amber or red, and a ⚠ in front of the card's line on Horizon's board, updated once a day | — |

The rules start as **examples**: UK Insurance Premium Tax 12 % and Danish damage insurance tax 1.1 % are the standard rates; the Danish motor rate, Sweden (motor: traffic premium tax on the traffic part only, which the invoice does not show, so not checked), the commission rates and the payment accounts of the samples must be replaced with the real figures. In demo mode HIPPO knows the sample policies (Aviva's cyber policy at a lower premium, one Länsförsäkringar policy missing), Aviva's known account is not the one on its sample invoice, and Länsförsäkringar billed a truck last year that is not on this year's invoice, so every check has something to show.

**Booking file for the finance system:** a stored invoice has **Download the booking file (CSV)** on its page, and the runs list a booking file of every stored invoice (`GET /api/bookings.csv?since=YYYY-MM-DD`). One row per line (semicolon separated, UTF-8): insurer, policyholder, invoice and payment details, cover, policy, premium, tax and amount (what the policyholder pays), the commission rate and the commission, and what goes on to the insurer (amount minus commission). Corrected values are used.

## Accuracy (development runs)

`make run` adds two evaluation nodes to the graph (`pipeline/evaluate.py`): `evaluate` after `handoff` in every invoice branch compares the result with `<name>.json` next to the PDF and writes `eval.json` into the invoice's run folder; `score` after all branches computes accuracy per key. The keys compared are the keys in the answer file, each against the same key in the result's `values` (in `handoff.json`); no list of keys lives in the code, so adding a key to the answer files adds it to the score. Values are compared by type: numbers within 0.01, text ignoring surrounding spaces and upper/lower case, true/false exactly, objects by the answer's keys and lists item by item; a key missing from the result counts as wrong, and result keys the answer file does not have are listed as `not_checked` in `eval.json`. Invoices without an answer file are not scored.

The result is printed (`Accuracy: all keys right: 8/9 invoices | invoice_date 9/9 | net 8/9 | ...`), stored in `run.json` (`score`, `evaluations`) next to the hyperparameters and their hashes, and shown in `summary.md` (a `correct` column per PDF, e.g. `5/6 (wrong: net)`, and a per-key table). The Docker server builds the graph without these nodes (`build_graph(cfg)`; the CLI uses `build_graph(cfg, evaluate=True)`).

## Front end (web page)

A React + Vite app in `frontend/`: drop one or more invoice PDFs, and each gets a card with its status (ok / partial / failed), the extracted values, any problems, and the pipeline's steps (status, cache, time, tokens). Files are sent one after another; nothing is stored.

```bash
docker compose up --build -d        # page on http://localhost:8080 (PORT=... to change)
docker compose down                 # stop
```

Compose runs the service (`hiro-runs`: the built page on port 8080, its own API, and every other `/api/*` forwarded to the pipeline, so the browser needs no CORS; `backend/service/web.py`), the pipeline (`hiro-pipeline`, only reachable from the service), the database and, once before the service, `hiro-migrate`; all with a read-only filesystem. The API's response is documented at http://localhost:8080/api/openapi.json (`InvoiceResponse`).

Development with hot reload:

```bash
make dev-api                                       # API on http://localhost:8010
make dev-web                                       # page on http://localhost:5180, /api -> :8010
npm run test                                       # Vitest + Testing Library (API calls mocked)
```

The page shows whatever keys the API returns in `values` and `steps`, so a new field in `InvoiceValues` appears without front-end changes. There is no login: for a cloud deployment, put the cloud's sign-in in front of the service (e.g. Azure Container Apps authentication with Microsoft Entra ID).

## Inside Horizon (HIRO)

**Inside Horizon, the tables are in Horizon's one database**: database `horizon`, schema `hiro`, with the login `hiro` (password `HIRO_DB_PASSWORD` in this project's `deploy/docker/.env`), which owns only that schema and starts there. Look them up with `make hiro-db` in horizon, or `make db` there for every app's schema; Horizon's README, "The database", has the picture. Run on its own (`make up` here), the app keeps its own small database.

Horizon (the AI task board) runs this project as its invoice app, HIRO. Horizon holds no HIRO code: this project reads, keeps and shows its results, and Horizon only gets a card per result (status, one line of text and a link). Horizon builds the images from this folder and starts the same containers as `make up` here (with Horizon's database instead of `hiro-db`):

| Container | What it does |
|---|---|
| `hiro-pipeline` | `POST /invoices`: reads one PDF with the settings in `hyperparams.py`; stores nothing (read-only) |
| `hiro-runs` | the service (`backend/service/`, `python -m service`): takes PDFs from Horizon's mail handler (`POST /inbox`), reads each with `hiro-pipeline`, keeps everything in `hiro-db` (the PDFs in `hiro-documents`), reports each run to Horizon's board, and serves the web page with the pipeline's API under `/api` (`service/web.py`) |
| `hiro-migrate` | once, before `hiro-runs`: `python -m database upgrade retention` (the tables to the latest revision, documents out of the database, retention) |
| `hiro-db` | HIRO's database (PostgreSQL): every run and read (see *HIRO's database* below); the PDFs are in the volume `hiro-documents` |

**One PDF, one run, one link.** Each PDF is its own run, also when one mail brings several invoices. Its id (`hiro-20261208-1a2b3c4d`) is also the task id in Horizon, and the card links to `/runs/<run id>`:

| Path | Page |
|---|---|
| `/runs/<id>` | One run: the values, problems and steps (`InvoiceDetails`, as on the upload page), the PDF, the mail it came from, links to the other invoices from the same mail, **Store the result** (Horizon moves the card to Completed) and **Read again** (the card goes back to Running; the PDF is read with the settings in `hyperparams.py` now) |
| `/runs` | The latest runs |
| `/` | The upload page, as before (nothing stored, nothing sent to Horizon) |

There is no login: anyone who can reach the page can open runs and store results (in the cloud, put a company sign-in in front, as for the upload page). Horizon's demo mode changes nothing about reading: HIRO always uses the pipeline, so without `LLAMA_CLOUD_API_KEY` and `GROQ_API_KEY` every invoice ends as "Could not read the PDF … Needs a manual check". Horizon's demo controls reach `hiro-runs` (`/demo/status`, `pause`, `resume`, `reset`) when `DEMO_MODE=true` and `DEMO_CONTROL_TOKEN` match.

The run service's settings are environment variables, not hyperparameters (`service/settings.py`: `DATABASE_URL`, `PUBLIC_URL`, `PIPELINE_URL`, `HORIZON_URL`, `HORIZON_API_KEY`, `INBOX_TOKEN`, ...). Standalone (`make up` here) it has no Horizon and no mailbox, so `/runs` stays empty.

Local development with hot reload: `make dev-api` (pipeline, :8010), `make dev-runs` (run service, :8011, a SQLite database in `.runs-data/`) and `make dev-web` (page, :5180). Tests: `make test` (the service's are in `tests/service/`, with a fake pipeline and a fake Horizon; `test_contracts.py` checks it against Horizon's `contracts/` when the horizon project is next to this one).

## HIRO's database

Everything HIRO does is kept in one database (`database/`), so the result of every read of every PDF can be found afterwards. Nothing is overwritten: **Read again** adds a read.

| Table | One row per | Holds |
|---|---|---|
| `documents` | distinct PDF | its SHA-256 (`sha256`: the same PDF, the same value), first file name, size, the PDF itself |
| `runs` | PDF received from the mailbox | its id (also the task id in Horizon and the link `/runs/<id>`), `task_short_id`: the number on its card in Horizon (`#by6f`; the card is at Horizon's `/t/by6f`), the PDF's `document_sha256`, the mail (`mail_id`, `source`: from, subject), status (`STAGED` → `RUNNING` → `READY` → `STORED`), when it was received and stored |
| `reads` | time the PDF was read | `number` (1, 2, … for Read again), start and end, `outcome` (`ok`, `partial`, `failed`), `settings` (hyperparams.py as used) and `settings_hash`, `answer` (the pipeline's whole answer: values, problems, steps), `result` (JSON, below), the error |
| `outbox` | update for Horizon | sent in order, retried while Horizon is down |
| `insurers` | insurer and index year | `name` (as in `last_year_premiums`), `country`, `increase_min_pct` and `increase_max_pct` (how much a premium may rise from `index_year` to the next year), `aliases` (its names on invoices) |
| `last_year_premiums` | insurer, policy and year | `premium` (before tax), `currency`, `policyholder`, `description`, `source_run_id` (the stored invoice it came from) |
| `premium_changes` | change to the premium index | `table_name`, `item`, `field` (or added/deleted), `old_value`, `new_value`, `changed_by`, `source` (page, or `run <id>`), `changed_at` |
| `corrections` | corrected value | `run_id`, `read_number`, `field` (`total`, `lines.3.premium`), `read_value`, `new_value`, `corrected_by`, `corrected_at` |
| `customer_letters` | letter sent to a policyholder | `run_id`, `subject`, `text` (as sent), `sent_by`, `sent_at` |
| `tax_rules` | country and cover | `rate_pct` (empty: not checked), `note` |
| `commission_rates` | insurer and cover (`*` = every) | `rate_pct` |
| `payment_accounts` | insurer and account | the account as on the invoice, `note` |
| `alembic_version` | — | the revision this database is at (see below) |
| `run_results` (view) | finished read | the invoice's values as columns (`invoice_date`, `due_date`, `currency`, `net`, `vat`, `total`) next to the run, the mail and the settings; `summary` (text) and `result` (JSON); `latest` marks each run's latest read |

`result` (in `reads`, and the latest one in `runs`) is JSON (`jsonb` in PostgreSQL):

```json
{"summary": "DKK 22,759.63, due 2026-12-05. Ready to approve.",
 "outcome": "ok",
 "values": {"invoice_date": "2026-11-21", "due_date": "2026-12-05", "currency": "DKK",
            "net": 18207.7, "vat": 4551.93, "total": 22759.63},
 "problems": [], "error": null}
```

`summary` is the line on Horizon's card; `values` are whatever `InvoiceValues` holds, so a new field appears here without a database change.

The pipeline puts the settings in every answer (`settings`: `hash` and `params`, `pipeline/server.py`), so each read records exactly which hyperparameters produced it.

**Looking things up** (inside Horizon: `make hiro-db` there, in the schema `hiro` of Horizon's database; standalone: this project's own database):

```sql
-- set an insurer's real indexation for 2026 -> 2027
UPDATE insurers SET increase_min_pct = 4.0, increase_max_pct = 7.5, updated_at = now()
WHERE name = 'Tryg' AND index_year = 2026;

-- add last year's premium for a policy
INSERT INTO last_year_premiums (insurer, policy_number, year, premium, currency, policyholder, updated_at)
VALUES ('Tryg', '40-118-0233', 2026, 36794.26, 'DKK', 'Vesterhavets Byggeselskab A/S', now());

-- every result, newest first
SELECT run_id, file_name, read_number, finished_at, invoice_date, due_date, currency, total, outcome
FROM run_results ORDER BY finished_at DESC;

-- the run behind a card on Horizon's board (#by6f)
SELECT * FROM run_results WHERE task_short_id = 'by6f';

-- every run and read of one PDF (its fingerprint is on the run page)
SELECT * FROM run_results WHERE pdf_sha256 = '<sha256>' ORDER BY finished_at;

-- inside the JSON result (PostgreSQL)
SELECT run_id, result->>'summary', result->'values'->>'total', result->'problems' FROM reads;

-- what changed when the settings changed
SELECT settings_hash, COUNT(*), AVG(total) FROM run_results GROUP BY settings_hash;

-- the full answer of one read, and the PDF
SELECT answer FROM reads WHERE run_id = 'hiro-20261208-1a2b3c4d' AND number = 1;
SELECT location, removed_at FROM documents WHERE sha256 = '<sha256>';   -- the PDF: in the document store
```

The web page shows the same per run: every read with its settings hash and result, and the other runs of the same PDF. The API: `GET /api/runs?pdf=<sha256>`.

HIRO stores the card number from Horizon's answer whenever it creates or updates the card; runs made before that get it from Horizon when the service starts. A column added in a newer version is a revision (see below), keeping the data.

**Where it runs:** PostgreSQL in Docker (`hiro-db`, data in the `hiro-db-data` volume) and on Azure; SQLite for the tests and `make dev-runs` (the same code, SQLAlchemy). `DATABASE_URL` decides.

**Changing the tables: Alembic.** Every change is a revision in `backend/database/alembic/versions/` (`0001_baseline`: the tables as they were in December 2026; `0002`: documents outside the database). `python -m database upgrade` brings a database to the latest revision and rebuilds the `run_results` view; in Docker the one-shot `hiro-migrate` runs it before the service, which then refuses to start on an older database (`MIGRATE_ON_START=false`). Locally and in the tests the service upgrades on start. A database from before Alembic gets its old steps once (`database/legacy.py`, such as turning `result` from text into JSON) and is marked as at the baseline. Change `tables.py`, then add a revision; only add in one release, remove a column one release after the code stopped using it, and never edit a revision that has run.

**The PDFs are not in the database** when `DOCUMENTS_URL` is set (Docker: `file:///data/documents`, the volume `hiro-documents`; Azure: `azure://<account>/<container>`, Blob Storage with the app's managed identity). `documents` then keeps each PDF's SHA-256 and `location`; `python -m database upgrade` moves PDFs still in the database out, checking each against its SHA-256. `DOCUMENT_RETENTION_DAYS` removes a stored run's PDF that many days after it was stored (`python -m database retention`, also run by `hiro-migrate`); the run, its reads and corrections stay, and `removed_at` says when. 0 keeps them. The tests run on SQLite; `TEST_DATABASE_URL=postgresql://…/hiro_test make test-py tests/test_runs.py` also runs them on PostgreSQL (it empties that database: never point it at real data).

### On Azure

| Part | Azure service |
|---|---|
| `hiro-db` | **Azure Database for PostgreSQL – Flexible Server** (a small Burstable tier is enough to start), database `hiro`. Backups are automatic (point-in-time restore, 7 days by default, up to 35); turn on geo-redundant backup if the results must survive a region outage. Reach it privately (VNet integration or a private endpoint), not from the internet |
| `hiro-runs` | **Azure Container Apps**, one replica, with `DATABASE_URL=postgresql://<user>:<password>@<server>.postgres.database.azure.com:5432/hiro?sslmode=require` as a secret (or from Key Vault) and `DOCUMENTS_URL=azure://<account>/<container>`. No volume, so it can be restarted or redeployed freely; it also serves the web page |
| `hiro-migrate` | a **Container Apps Job**, run before each new version: `python -m database upgrade retention` |
| `hiro-pipeline` | Azure Container Apps, internal only; the pipeline's keys as secrets |
| the PDFs | **Azure Blob Storage**, a private container |

Afterwards the results are in that database: connect with `psql`, Azure Data Studio, pgAdmin or a BI tool (Power BI has a PostgreSQL connector) and query `run_results` as above. Use a separate read-only database user for that, not the service's own.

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
- The CLI (`make run`) still reads `.env`, writes readable run folders and uses the cache.

## API keys (.env)

Put keys in `.env` in the project root (gitignored; `.env.example` is the template). `main.py` loads it at start; empty values are ignored and variables already set in your shell win.

- `LLAMA_CLOUD_API_KEY`: for `parse.engine="llamaparse"` (the default). LlamaParse uploads each PDF to LlamaCloud; results are cached, so a PDF is only sent again when its content or the parse settings change.
  Parsing uses the cheapest tier, `tier="fast"` (1 credit = about $0.0015 per page, no AI model, fine for PDFs with a text layer). For scanned or complex layouts set `tier="cost_effective"` (3 credits) or higher in `ParseParams`.
- `LLAMA_CLOUD_BASE_URL`: the LlamaCloud region. Leave empty for US keys; EU keys need `https://api.cloud.eu.llamaindex.ai` (otherwise: "Invalid API Key. Please check your region").
- `GROQ_API_KEY`: every LLM call uses Groq's free tier, one model per step: dates and amounts on `openai/gpt-oss-20b`, the invoice lines on the larger `openai/gpt-oss-120b`. Each model allows 1K requests a day, so up to 500 PDFs a day (dates and amounts share a model). Get a free key, no card, at https://console.groq.com/keys.
- `GEMINI_API_KEY`: only if you switch a step to `provider="gemini"` (for example `gemini-3.5-flash-lite`, or Gemma 4 31B `gemma-4-31b-it`; check the IDs your key can use with `uv run python -m scripts.list_gemini_models`). Gemma models get the system prompt and the JSON format inside the message, and the JSON is read from the reply. Get a key at https://aistudio.google.com/apikey.
- `ANTHROPIC_API_KEY`: only if you switch a step to `provider="anthropic"`.

**Groq free tier.** No cost, but rate-limited per organization and model: 30 requests and 8K tokens a minute, 1K requests a day (your limits: https://console.groq.com/settings/limits). The tokens a minute bind first, so `RunSettings.llm_requests_per_minute` sets `openai/gpt-oss-20b` to 4 (the dates and amounts steps, about 2K tokens a call) and `openai/gpt-oss-120b` to 2 (the lines step, about 4K): about 2 invoices a minute. The server shares these limits across all requests, and HIRO's Groq client (`GroqLLM` in `pipeline/llm.py`, plain HTTPS, no SDK) retries `429` responses after the wait Groq asks for (`retry-after`), else with growing waits (`llm_retries`). Once a daily limit is reached, steps fail until it resets. The request asks for the step's JSON schema (structured output, best effort) and the answer is validated against it; the gpt-oss models reason first, kept short with `reasoning_effort="low"` (`GroqSettings`). Groq keeps no inputs or outputs by default; check its terms and set Zero Data Retention (Data Controls) before sending real invoices.

**Gemini free tier** (if a step uses Gemini). A key from a Google project without billing is on the free tier: no cost, but rate-limited per project (https://aistudio.google.com/rate-limit), and the SDK retries `429` responses with growing waits. Per Google's terms, free-tier prompts and responses may be used to improve Google's products and read by human reviewers, and Google asks not to send confidential or personal data; services offered to users in the EEA, Switzerland or the UK must use the paid tier. Use the free tier for the synthetic samples; use a paid key for real invoices.

Which LLM a step uses is set per step in `hyperparams.py`: `provider="groq"`, `"gemini"` or `"anthropic"`, and `model`. All providers get the same system prompt and prompt and must return the same JSON shape (validated with the same Pydantic models), so results are interchangeable. The provider is part of the cache key. Not needed after `ant auth login`.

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
