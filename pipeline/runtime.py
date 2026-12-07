"""Per-run services shared by all nodes and branches.

Passed to nodes through ``config["configurable"]["runtime"]``.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from langchain_core.runnables import RunnableConfig

from .cache import Cache
from .llm import AnthropicLLM, LLMClient, LLMResult, RateLimiter

PROMPTS_DIR = Path(__file__).parent / "prompts"


def load_prompt(prompt_id: str) -> str:
    return (PROMPTS_DIR / f"{prompt_id}.txt").read_text(encoding="utf-8")


@dataclass
class Runtime:
    cache: Cache
    limiter: RateLimiter
    llm: LLMClient | None = None
    # Downstream LLM agent: called with every validated handoff payload.
    downstream: Callable[[dict[str, Any]], None] | None = None
    llm_calls: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def call_llm(self, **kwargs: Any) -> LLMResult:
        with self._lock:
            if self.llm is None:
                self.llm = AnthropicLLM()
        self.limiter.acquire()
        with self._lock:
            self.llm_calls += 1
        return self.llm.extract(**kwargs)


def get_runtime(config: RunnableConfig) -> Runtime:
    try:
        return config["configurable"]["runtime"]
    except (KeyError, TypeError) as exc:
        raise RuntimeError("Graph must be invoked with configurable.runtime") from exc
