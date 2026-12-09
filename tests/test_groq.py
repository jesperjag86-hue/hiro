"""Groq as an LLM provider (a fake HTTP post: no network, no API key)."""

import json

import pytest

from pipeline.llm import GroqLLM, GroqSettings, LLMError
from pipeline.nodes.dates import InvoiceDates
from tests.conftest import get_config, run_pipeline


def reply(content, finish="stop", usage=None):
    body = {"choices": [{"message": {"role": "assistant", "content": content}, "finish_reason": finish}],
            "usage": usage or {"prompt_tokens": 120, "completion_tokens": 30}}
    return 200, {}, json.dumps(body).encode()


class FakePost:
    """Answers each request with the next answer (the last one repeats); records the requests."""

    def __init__(self, *answers):
        self.answers, self.requests = list(answers), []

    def __call__(self, url, body, api_key, timeout):
        self.requests.append(body)
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]


@pytest.fixture
def key(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")


def groq(post, **kw):
    waits = []
    return GroqLLM(post=post, sleep=waits.append, **kw), waits


def test_request_has_the_system_prompt_the_schema_and_low_reasoning(key):
    post = FakePost(reply('{"invoice_date": "2026-11-03", "due_date": null}'))
    llm, _ = groq(post)
    res = llm.extract(model="openai/gpt-oss-20b", system="sys", prompt="<invoice>x</invoice>", schema=InvoiceDates)
    assert res.output == InvoiceDates(invoice_date="2026-11-03", due_date=None)
    assert (res.input_tokens, res.output_tokens) == (120, 30)
    body = post.requests[0]
    assert body["model"] == "openai/gpt-oss-20b" and body["temperature"] == 0
    assert body["messages"] == [{"role": "system", "content": "sys"}, {"role": "user", "content": "<invoice>x</invoice>"}]
    assert body["response_format"] == {"type": "json_schema", "json_schema": {
        "name": "InvoiceDates", "schema": InvoiceDates.model_json_schema()}}
    assert body["reasoning_effort"] == "low" and body["include_reasoning"] is False


def test_other_models_get_no_reasoning_settings(key):
    post = FakePost(reply('{"invoice_date": null, "due_date": null}'))
    llm, _ = groq(post)
    llm.extract(model="qwen/qwen3.8-27b", system="s", prompt="p", schema=InvoiceDates)
    assert "reasoning_effort" not in post.requests[0]


def test_rate_limits_wait_as_groq_asks_then_succeed(key):
    post = FakePost((429, {"Retry-After": "7"}, b"slow down"), (503, {}, b"busy"),
                    reply('{"invoice_date": null, "due_date": null}'))
    llm, waits = groq(post)
    llm.extract(model="m", system="s", prompt="p", schema=InvoiceDates)
    assert waits == [7.0, 10.0] and len(post.requests) == 3  # retry-after, else 5 s doubling


def test_gives_up_after_the_retries(key):
    llm, waits = groq(FakePost((429, {}, b"rate limited")), retries=2, settings=GroqSettings(max_wait_seconds=6))
    with pytest.raises(LLMError, match="HTTP 429 3 times"):
        llm.extract(model="m", system="s", prompt="p", schema=InvoiceDates)
    assert waits == [5.0, 6.0]


@pytest.mark.parametrize("answer,message", [
    ((400, {}, b'{"error": "Generated JSON does not match the expected schema"}'), "refused the request"),
    (reply('{"invoice_date": "x"', finish="length"), "max_completion_tokens"),
    (reply(""), "no output"),
    (reply('{"invoice_date": 5}'), "does not match the schema"),
    ((200, {}, b"not json"), "did not answer with a chat completion"),
])
def test_unusable_answers_raise(key, answer, message):
    llm, _ = groq(FakePost(answer))
    with pytest.raises(LLMError, match=message):
        llm.extract(model="m", system="s", prompt="p", schema=InvoiceDates)


def test_missing_groq_key_fails_per_pdf_not_the_run(workdir):
    rec = run_pipeline(get_config("llm"), data_dir=workdir["data"], run_root=workdir["runs"],
                       cache_root=workdir["cache"])
    assert rec["summary"]["partial"] == 3 and rec["summary"]["failed"] == 0
    assert "GROQ_API_KEY is not set" in rec["results"][0]["errors"][0]


def test_groq_end_to_end_with_the_settings_in_hyperparams(workdir, mock_llm):
    rec = run_pipeline(get_config(), data_dir=workdir["data"], run_root=workdir["runs"], cache_root=workdir["cache"])
    assert rec["summary"]["ok"] == 3
    assert mock_llm.models_used == {"openai/gpt-oss-20b", "openai/gpt-oss-120b"}
    assert rec["params_check"] == {"unused": {}, "not_run": []}
