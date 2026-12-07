"""LLM access for the extractor nodes: a client protocol, the Anthropic
implementation and a shared rate limiter."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Protocol

from pydantic import BaseModel

class LLMError(RuntimeError):
    pass


@dataclass
class LLMResult:
    output: BaseModel
    input_tokens: int = 0
    output_tokens: int = 0


class LLMClient(Protocol):
    def extract[T: BaseModel](self, *, model: str, system: str, prompt: str, schema: type[T]) -> LLMResult: ...


class RateLimiter:
    """Thread-safe limiter that spaces calls evenly (at most
    ``requests_per_minute``), shared by every branch and LLM node of a run, and
    by every request of the server. 0 = no limit."""

    def __init__(self, requests_per_minute: float):
        self.interval = 60.0 / requests_per_minute if requests_per_minute > 0 else 0.0
        self._lock = threading.Lock()
        self._next = 0.0

    def acquire(self, model: str | None = None) -> None:
        """Wait for a slot. ``model`` is ignored: one limit for every model."""
        if self.interval == 0.0:
            return
        with self._lock:
            now = time.monotonic()
            slot = max(now, self._next)
            self._next = slot + self.interval
        delay = slot - now
        if delay > 0:
            time.sleep(delay)


class ModelRateLimits:
    """One RateLimiter per model (free-tier limits are per model), created on
    first use; models not in ``per_model`` get ``default`` requests per minute."""

    def __init__(self, per_model: dict[str, float], default: float):
        self.per_model, self.default = dict(per_model), default
        self._limiters: dict[str, RateLimiter] = {}
        self._lock = threading.Lock()

    @classmethod
    def from_settings(cls, run: Any) -> "ModelRateLimits":
        return cls(run.llm_requests_per_minute, run.llm_default_requests_per_minute)

    def acquire(self, model: str | None = None) -> None:
        with self._lock:
            limiter = self._limiters.get(model)
            if limiter is None:
                limiter = RateLimiter(self.per_model.get(model, self.default))
                self._limiters[model] = limiter
        limiter.acquire()


class AnthropicLLM:
    """Structured extraction with the Anthropic SDK (``messages.parse``)."""

    def __init__(self, client=None, retries: int = 2):
        if client is None:
            import anthropic

            # credentials from env / `ant auth login`; the SDK retries 429 / 5xx itself
            client = anthropic.Anthropic(max_retries=retries)
        self.client = client

    def extract[T: BaseModel](self, *, model: str, system: str, prompt: str, schema: type[T]) -> LLMResult:
        response = self.client.messages.parse(
            model=model,
            max_tokens=16000,
            system=system,
            messages=[{"role": "user", "content": prompt}],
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


class GeminiLLM:
    """Structured extraction with the Google Gen AI SDK (``generate_content``
    with a JSON schema). The API key comes from GEMINI_API_KEY (GOOGLE_API_KEY
    wins if both are set)."""

    def __init__(self, client=None, retries: int = 5):
        if client is None:
            import os

            if not (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")):
                raise LLMError("GEMINI_API_KEY is not set: add it to the .env file")
            from google import genai
            from google.genai import types

            # The SDK retries 429 (free-tier rate limit) and 5xx with growing waits.
            retry = types.HttpRetryOptions(attempts=retries + 1, initial_delay=5.0, max_delay=60.0)
            client = genai.Client(http_options=types.HttpOptions(retry_options=retry))
        self.client = client

    def extract[T: BaseModel](self, *, model: str, system: str, prompt: str, schema: type[T]) -> LLMResult:
        from google.genai import types
        from pydantic import ValidationError

        if model.startswith("gemma-"):
            # Gemma on the Gemini API has not supported system instructions or
            # JSON-schema output, so both go into the message and the JSON is
            # read from the reply text.
            contents = gemma_prompt(system, prompt, schema)
            config = None
        else:
            contents = prompt
            config = types.GenerateContentConfig(
                system_instruction=system,
                response_mime_type="application/json",
                response_json_schema=schema.model_json_schema(),
            )
        response = self.client.models.generate_content(model=model, contents=contents, config=config)
        text = json_text(response.text or "")
        if not text:
            feedback = getattr(response, "prompt_feedback", None)
            reason = getattr(feedback, "block_reason", None)
            raise LLMError(f"Gemini returned no output (block reason: {reason})")
        try:
            output = schema.model_validate_json(text)
        except ValidationError as exc:
            raise LLMError(f"Gemini output does not match the schema: {exc.errors()[:2]}") from exc
        usage = response.usage_metadata
        return LLMResult(
            output=output,
            input_tokens=(usage.prompt_token_count or 0) if usage else 0,
            # Thinking tokens are billed as output.
            output_tokens=((usage.candidates_token_count or 0) + (usage.thoughts_token_count or 0)) if usage else 0,
        )


def gemma_prompt(system: str, prompt: str, schema: type[BaseModel]) -> str:
    """One message for models without system instructions or JSON mode."""
    import json

    return (
        f"{system.strip()}\n\n{prompt.strip()}\n\n"
        "Answer with only a JSON object (no other text) that matches this JSON schema:\n"
        f"{json.dumps(schema.model_json_schema())}"
    )


def json_text(text: str) -> str:
    """The JSON object in a reply: strips ```json fences and text around it."""
    import re

    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.DOTALL)
    if fenced:
        return fenced.group(1)
    start, end = text.find("{"), text.rfind("}")
    return text[start:end + 1] if 0 <= start < end else text.strip()


def default_llm_factories(retries: int) -> dict[str, Callable[[], LLMClient]]:
    """provider name (hyperparams ``provider``) -> client constructor."""
    return {
        "anthropic": lambda: AnthropicLLM(retries=retries),
        "gemini": lambda: GeminiLLM(retries=retries),
    }
