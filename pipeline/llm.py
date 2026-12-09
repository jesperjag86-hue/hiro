"""LLM access for the extractor nodes: a client protocol, the Anthropic, Gemini and
Groq implementations and a shared rate limiter."""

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


@dataclass(frozen=True)
class GroqSettings:
    """How HIRO calls Groq (https://console.groq.com/docs): its OpenAI-style chat API,
    with the step's JSON schema as structured output. The gpt-oss models reason
    before they answer; "low" keeps that short, and the reasoning text is not sent back."""

    url: str = "https://api.groq.com/openai/v1/chat/completions"
    reasoning_models: tuple[str, ...] = ("openai/gpt-oss-",)  # take reasoning_effort / include_reasoning
    reasoning_effort: str = "low"
    max_completion_tokens: int = 16000  # one entry per invoice line needs room; reasoning counts too
    timeout_seconds: float = 120
    first_wait_seconds: float = 5.0  # 429 / 5xx without a retry-after header: 5, 10, 20, ... seconds
    max_wait_seconds: float = 60.0


# (url, JSON body, API key, timeout) -> (HTTP status, response headers, response body); replaced in tests
GroqPost = Callable[[str, dict[str, Any], str, float], tuple[int, dict[str, str], bytes]]


def groq_post(url: str, body: dict[str, Any], api_key: str, timeout: float) -> tuple[int, dict[str, str], bytes]:
    """POST with the standard library (no SDK): Groq's API is plain JSON over HTTPS."""
    import json
    import urllib.error
    import urllib.request

    request = urllib.request.Request(
        url, data=json.dumps(body).encode(), method="POST",
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json",
                 "User-Agent": "hiro-invoice-pipeline"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, dict(response.headers), response.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers or {}), e.read()


class GroqLLM:
    """Structured extraction with Groq (free tier: https://console.groq.com/keys). The API key
    comes from GROQ_API_KEY. Rate limits (429) and server errors are retried with the wait
    Groq asks for (retry-after), else growing waits."""

    def __init__(self, retries: int = 5, settings: GroqSettings | None = None, post: GroqPost | None = None,
                 sleep: Callable[[float], None] = time.sleep):
        import os

        self.api_key = os.environ.get("GROQ_API_KEY", "")
        if not self.api_key:
            raise LLMError("GROQ_API_KEY is not set: add it to the .env file")
        self.retries, self.settings, self.sleep = retries, settings or GroqSettings(), sleep
        self.post = post

    def body[T: BaseModel](self, model: str, system: str, prompt: str, schema: type[T]) -> dict[str, Any]:
        s = self.settings
        body: dict[str, Any] = {
            "model": model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
            "temperature": 0,
            "max_completion_tokens": s.max_completion_tokens,
            # Best effort (not strict): Groq's strict mode needs every field required, and
            # the answer is validated against the schema here anyway.
            "response_format": {"type": "json_schema",
                                "json_schema": {"name": schema.__name__, "schema": schema.model_json_schema()}},
        }
        if model.startswith(s.reasoning_models):
            body.update(reasoning_effort=s.reasoning_effort, include_reasoning=False)
        return body

    def _wait(self, attempt: int, headers: dict[str, str]) -> float:
        retry_after = {k.lower(): v for k, v in headers.items()}.get("retry-after")
        try:
            wait = float(retry_after) if retry_after else self.settings.first_wait_seconds * 2 ** attempt
        except ValueError:
            wait = self.settings.first_wait_seconds * 2 ** attempt
        return min(wait, self.settings.max_wait_seconds)

    def extract[T: BaseModel](self, *, model: str, system: str, prompt: str, schema: type[T]) -> LLMResult:
        import json

        from pydantic import ValidationError

        post = self.post or groq_post  # looked up per call, so tests can replace groq_post
        body = self.body(model, system, prompt, schema)
        for attempt in range(self.retries + 1):
            status, headers, raw = post(self.settings.url, body, self.api_key, self.settings.timeout_seconds)
            if status == 429 or status >= 500:
                if attempt == self.retries:
                    raise LLMError(f"Groq answered HTTP {status} {attempt + 1} times: {raw[:200].decode(errors='replace')}")
                self.sleep(self._wait(attempt, headers))
                continue
            break
        if status != 200:
            raise LLMError(f"Groq refused the request: HTTP {status} {raw[:300].decode(errors='replace')}")
        try:
            data = json.loads(raw)
            choice = data["choices"][0]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LLMError("Groq did not answer with a chat completion") from exc
        if choice.get("finish_reason") == "length":
            raise LLMError("Groq's output hit max_completion_tokens before finishing")
        text = json_text(choice.get("message", {}).get("content") or "")
        if not text:
            raise LLMError("Groq returned no output")
        try:
            output = schema.model_validate_json(text)
        except ValidationError as exc:
            raise LLMError(f"Groq output does not match the schema: {exc.errors()[:2]}") from exc
        usage = data.get("usage") or {}
        return LLMResult(output=output, input_tokens=usage.get("prompt_tokens", 0) or 0,
                         output_tokens=usage.get("completion_tokens", 0) or 0)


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
        "groq": lambda: GroqLLM(retries=retries),
    }
