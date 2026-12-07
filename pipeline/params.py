"""Helpers around the hyperparameter classes in hyperparams.py.

- A config's fields (except ``run``) are its node sections; each must match a
  node in ``pipeline.graph.invoice_nodes()`` (checked when the graph is built).
- Every field takes part in the node's cache key, together with the node's
  code version (``NodeSpec.version``).
- After a run, any field that is set (not None) but was never read by its node
  is reported as unused; ``--strict`` makes that an error.
"""

from __future__ import annotations

from dataclasses import fields
from typing import Any


def node_params(cfg: Any) -> dict[str, Any]:
    """Params per node section: every field of the config except ``run``."""
    return {f.name: getattr(cfg, f.name) for f in fields(cfg) if f.name != "run"}


def trackable_fields(params: Any) -> list[str]:
    """Fields the node must read: every field that is set (not None)."""
    return [f.name for f in fields(params) if getattr(params, f.name) is not None]


def require_llm_settings(params: Any) -> None:
    missing = [f for f in ("provider", "model", "system_prompt", "prompt") if not getattr(params, f)]
    if missing:
        raise ValueError(f"{type(params).__name__}: method='llm' needs {', '.join(missing)}")
    if "{text}" not in params.prompt:
        raise ValueError(f"{type(params).__name__}: prompt must contain {{text}} for the invoice text")


def render_prompt(template: str, text: str) -> str:
    """Insert the invoice text at {text}. Other braces are left as written."""
    return template.replace("{text}", text)
