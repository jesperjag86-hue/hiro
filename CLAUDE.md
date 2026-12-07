# Invoice pipeline: rules for coding agents

- Every change to a node's code bumps that node's `version` field in `pipeline/hyperparams.py` (and in `configs/*.yaml`), so old cache entries are not reused.
- Never edit files in `.cache/` by hand. Delete a folder if an entry must go.
- Never commit real invoices. Only the synthetic samples from `pipeline/samples.py` are tracked (`.data/**/*.pdf` is gitignored; samples were force-added).
- Run `uv run pytest` before every PR.
- New node: function in `pipeline/nodes/`, params dataclass in `hyperparams.py`, one `add_node` + edges in `pipeline/graph.py`, a field in `handoff.NODE_FIELDS` if the handoff should report it.
- Changing `HandoffPayload` means regenerating `schemas/handoff.schema.json` (`uv run python -m scripts.make_samples`) and bumping `SCHEMA_VERSION`.
