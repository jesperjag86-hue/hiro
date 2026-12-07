"""One frozen dataclass per node, plus YAML config loading.

Every field takes part in the node's cache key, so any change to a field
produces a new key. Bump ``version`` whenever the node's code changes.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

import yaml


@dataclass(frozen=True)
class ParseParams:
    engine: str = "pymupdf"  # only "pymupdf" is implemented in v1
    ocr: bool = False
    version: str = "1"  # bump when parser code changes


@dataclass(frozen=True)
class DateParams:
    method: str = "llm"  # "llm" or "rules"
    model: str = "claude-haiku-5-5"
    prompt_id: str = "dates_v1"
    # Part of the cache key only. The current Messages API rejects sampling
    # parameters, so this value is not sent with the request.
    temperature: float = 0.0
    version: str = "1"


@dataclass(frozen=True)
class AmountParams:
    method: str = "llm"  # "llm" or "rules"
    model: str = "claude-haiku-5-5"
    prompt_id: str = "amounts_v1"
    currency_default: str = "DKK"
    temperature: float = 0.0  # cache key only, see DateParams
    version: str = "1"


@dataclass(frozen=True)
class RunSettings:
    """Execution settings. Not hashed: they change speed, not results."""

    max_concurrency: int = 8
    requests_per_second: float = 5.0


@dataclass(frozen=True)
class PipelineConfig:
    parse: ParseParams = field(default_factory=ParseParams)
    dates: DateParams = field(default_factory=DateParams)
    amounts: AmountParams = field(default_factory=AmountParams)
    run: RunSettings = field(default_factory=RunSettings)

    def node_params(self) -> dict[str, Any]:
        return {"parse": self.parse, "dates": self.dates, "amounts": self.amounts}

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


_SECTIONS = {
    "parse": ParseParams,
    "dates": DateParams,
    "amounts": AmountParams,
    "run": RunSettings,
}


def config_from_dict(data: dict[str, Any] | None) -> PipelineConfig:
    data = data or {}
    unknown = set(data) - set(_SECTIONS)
    if unknown:
        raise ValueError(f"Unknown config sections: {sorted(unknown)}")
    kwargs = {}
    for name, cls in _SECTIONS.items():
        section = data.get(name) or {}
        allowed = {f.name for f in fields(cls)}
        bad = set(section) - allowed
        if bad:
            raise ValueError(f"Unknown keys in '{name}': {sorted(bad)}")
        kwargs[name] = cls(**section)
    return PipelineConfig(**kwargs)


def load_config(path: str | Path | None) -> PipelineConfig:
    if path is None:
        return PipelineConfig()
    with open(path, encoding="utf-8") as fh:
        return config_from_dict(yaml.safe_load(fh))
