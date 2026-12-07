# Invoice pipeline: rules for coding agents

- All hyperparameter values live in `hyperparams.py` (root folder) and nowhere else. Never hard-code a model or setting in node code; read it from the node's params.
- Every change to a node's code bumps that node's `version` in `pipeline/graph.invoice_nodes()` (part of the cache key), so old cache entries are not reused.
- Never edit files in `.cache/` by hand. Delete a folder if an entry must go.
- Never commit `.data/` (gitignored): no invoices in the repository, not even the synthetic samples. Tests generate the samples themselves (`sample_data` fixture).
- Run `uv run pytest` and `uv run python main.py --strict` before every PR; remove any parameter it reports as unused.
- New node: function in `pipeline/nodes/`, its own frozen params class (with its values as defaults) + a `PipelineConfig` field in `hyperparams.py`, one `NodeSpec` in `pipeline/graph.invoice_nodes()` plus its edges in `main.invoice_graph` (the handoff reads its fields from the same node specs).
- Changing `HandoffPayload` means regenerating `schemas/handoff.schema.json` (`uv run python -m scripts.make_samples`) and bumping the `schema_version` literal in `HandoffPayload`.
- No module-level global values (constants, configs, styles, regex tables). Put them in a frozen dataclass with defaults and pass an instance in as an argument. hyperparams.py has one configuration: the class defaults.
- `main.py` and `hyperparams.py` are shipped to other people: keep them minimal (graph wiring and config values only). Anything static goes into functions in the `pipeline` package.
- Never commit `.env` (API keys). Add new keys to `.env.example` with an empty value.
