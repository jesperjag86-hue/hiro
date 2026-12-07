"""Canonical JSON and cache keys.

key = sha256(canonical_json({params class + fields, inputs, prompt text}))[:16]

- inputs is the PDF's SHA-256 for the parser, the upstream node's key otherwise,
  so a parser change invalidates every downstream key.
- prompt text is included whenever the node uses a prompt file.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any

KEY_LENGTH = 16


def canonical_json(obj: Any) -> str:
    """Sorted keys, no whitespace, UTF-8 kept as is."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def params_payload(params: Any) -> dict[str, Any]:
    if not is_dataclass(params):
        raise TypeError(f"Expected a dataclass, got {type(params).__name__}")
    return {"class": type(params).__name__, "params": asdict(params)}


def params_hash(params: Any) -> str:
    return sha256_text(canonical_json(params_payload(params)))[:KEY_LENGTH]


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def file_sha256(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def cache_key(params: Any, inputs: dict[str, str], prompt_text: str | None = None) -> str:
    payload = {
        "node": params_payload(params),
        "inputs": inputs,
        "prompt": prompt_text,
    }
    return sha256_text(canonical_json(payload))[:KEY_LENGTH]
