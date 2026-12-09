# Invoice pipeline: rules for coding agents

- Layout: `hyperparams.py` in the project root; all other Python in `backend/` (`main.py`, `pipeline/`, `runs/`, `dummy_data/`, `tests/`, `pyproject.toml`, `Dockerfile`); `frontend/`; `deploy/docker/` (`compose.yaml`, `.env`). Paths below are inside `backend/` unless they say otherwise. Run Python through `make` (it runs in `backend/` with the root on PYTHONPATH).

- All hyperparameter values live in `hyperparams.py` (root folder) and nowhere else. Never hard-code a model or setting in node code; read it from the node's params.
- The cache key is a step's hyperparameters + its input only. After changing a step's code, delete its cache folder (`.cache/<step>/`) so old results are not reused (see README, "When does a step run again?").
- Never edit files in `.cache/` by hand. Delete a folder if an entry must go.
- Never commit `.data/` (gitignored): no invoices in the repository, not even the synthetic samples. Tests generate the samples themselves (`sample_data` fixture). Everything that creates dummy data lives in `dummy_data/`.
- Run `uv run pytest` and `uv run python main.py --strict` before every PR; remove any parameter it reports as unused.
- New step: function in `pipeline/nodes/`, its own frozen params class (values as defaults) + a `PipelineConfig` field of the same name in `hyperparams.py`, and `g.add_node(step(name, fn, cfg.<name>))` plus its edges in `main.invoice_graph`. There is no other registry of steps.
- No module-level global values (constants, configs, styles, regex tables). Put them in a frozen dataclass with defaults and pass an instance in as an argument. hyperparams.py has one configuration: the class defaults.
- `main.py` and `hyperparams.py` are shipped to other people: keep them minimal (graph wiring and config values only). Anything static goes into functions in the `pipeline` package.
- Never commit `.env` (API keys). Add new keys to `.env.example` with an empty value.
- `runs/` is the run service (HIRO inside Horizon): it keeps the PDFs, runs and reads in its database (`runs/store.py`, PostgreSQL or SQLite via `DATABASE_URL`) and talks to Horizon. Never overwrite or delete a read: Read again adds one. A change to an existing column is a new numbered step at the end of `migrations()` in `runs/store.py` (PostgreSQL and SQLite), with a test from the old shape; never edit a step that has run. The pipeline stays stateless; never give `pipeline/` a database or files to write. Run-service settings are environment variables in `runs/settings.py`, not hyperparameters.
- Checks: one file per check in `runs/checks/` (named after its key: `policy.py` is "Policy in HIPPO"), with `KEY` and `LABEL` at the top; register a new one in `CHECKS` (`runs/checks/__init__.py`), which gives the page its label and the file shown under it. Shared rules and helpers: `runs/checks/rules.py`.
