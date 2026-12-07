"""LLM access for the extractor nodes: a client protocol, the Anthropic
implementation and a shared rate limiter."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Protocol, TypeVar

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)


class LLMError(RuntimeError):
    pass


@dataclass
class LLMResult:
    output: BaseModel
    input_tokens: int = 0
    output_tokens: int = 0


class LLMClient(Protocol):
    def extract(self, *, model: str, system: str, text: str, schema: type[T]) -> LLMResult: ...


class RateLimiter:
    """Thread-safe limiter that spaces calls at least 1/rate seconds apart,
    shared by every branch and every LLM node in a run."""

    def __init__(self, requests_per_second: float):
        self.interval = 1.0 / requests_per_second if requests_per_second > 0 else 0.0
        self._lock = threading.Lock()
        self._next = 0.0

    def acquire(self) -> None:
        if self.interval == 0.0:
            return
        with self._lock:
            now = time.monotonic()
            slot = max(now, self._next)
            self._next = slot + self.interval
        delay = slot - now
        if delay > 0:
            time.sleep(delay)


class AnthropicLLM:
    """Structured extraction with the Anthropic SDK (``messages.parse``)."""

    def __init__(self, client=None):
        if client is None:
            import anthropic

            client = anthropic.Anthropic()  # credentials from env / `ant auth login`
        self.client = client

    def extract(self, *, model: str, system: str, text: str, schema: type[T]) -> LLMResult:
        response = self.client.messages.parse(
            model=model,
            max_tokens=16000,
            system=system,
            messages=[{"role": "user", "content": f"<invoice>\n{text}\n</invoice>"}],
            output_format=schema,
        )
        if response.stop_reason == "refusal":
            raise LLMError("Model declined the request (stop_reason=refusal)")
        if response.stop_reason == "max_tokens":
            raise LLMError("Model output hit max_tokens before finishing")
        if response.parsed_output is None:
            raise LLMError("Model returned no parsable output")
        return LLMResult(
            output=response.parsed_output,
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
        )
