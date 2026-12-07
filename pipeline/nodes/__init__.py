from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class NodeOutput:
    result: dict[str, Any]
    input_tokens: int = 0
    output_tokens: int = 0
