"""Record which hyperparameters a node actually reads."""

from __future__ import annotations

from dataclasses import fields
from typing import Any


class TrackedParams:
    """Read-only proxy around a params dataclass that records field reads.

    Node functions receive this instead of the dataclass. Hashing keeps using
    the raw dataclass, so computing a cache key never counts as a read.
    """

    __slots__ = ("_params", "_fields", "used")

    def __init__(self, params: Any):
        object.__setattr__(self, "_params", params)
        object.__setattr__(self, "_fields", {f.name for f in fields(params)})
        object.__setattr__(self, "used", set())

    def __getattr__(self, name: str) -> Any:
        if name in self._fields:
            self.used.add(name)
        return getattr(self._params, name)

    def __setattr__(self, name: str, value: Any) -> None:
        raise AttributeError("params are read-only")

    def __repr__(self) -> str:
        return f"TrackedParams({self._params!r}, used={sorted(self.used)})"
