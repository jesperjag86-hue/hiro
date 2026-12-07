"""Per-run services shared by all nodes and branches.

Passed to nodes through ``config["configurable"]["runtime"]``.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any, Callable

from langchain_core.runnables import RunnableConfig

from .cache import Cache
from .llm import LLMClient, LLMResult, ModelRateLimits, RateLimiter, default_llm_factories

@dataclass
class Runtime:
    cache: Cache
    limiter: RateLimiter | ModelRateLimits  # acquire(model) before every LLM call
    llm: LLMClient | None = None  # set: used for every provider (tests use a fake here)
    llm_factories: dict[str, Callable[[], LLMClient]] = field(default_factory=lambda: default_llm_factories(2))
    # Downstream LLM agent: called with every validated handoff payload.
    downstream: Callable[[dict[str, Any]], None] | None = None
    # LlamaParse client factory (options -> parser); None = the real LlamaParse.
    llamaparse: Callable[..., Any] | None = None
    # False: write nothing (no run folder files, no cache); results only in memory.
    persist: bool = True
    llm_calls: int = 0
    _clients: dict[str, LLMClient] = field(default_factory=dict, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def client_for(self, provider: str) -> LLMClient:
        if self.llm is not None:
            return self.llm
        with self._lock:
            if provider not in self._clients:
                if provider not in self.llm_factories:
                    raise ValueError(f"Unknown LLM provider '{provider}'. Choose one of: {', '.join(self.llm_factories)}")
                self._clients[provider] = self.llm_factories[provider]()
            return self._clients[provider]

    def call_llm(self, *, provider: str, **kwargs: Any) -> LLMResult:
        client = self.client_for(provider)
        self.limiter.acquire(kwargs.get("model"))
        with self._lock:
            self.llm_calls += 1
        return client.extract(**kwargs)


def get_runtime(config: RunnableConfig) -> Runtime:
    try:
        return config["configurable"]["runtime"]
    except (KeyError, TypeError) as exc:
        raise RuntimeError("Graph must be invoked with configurable.runtime") from exc
