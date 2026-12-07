from types import SimpleNamespace

import pytest

from pipeline.llm import AnthropicLLM, LLMError
from pipeline.nodes.dates import InvoiceDates


class FakeMessages:
    def __init__(self, response):
        self.response = response
        self.kwargs = None

    def parse(self, **kwargs):
        self.kwargs = kwargs
        return self.response


def client_returning(**resp):
    base = dict(stop_reason="end_turn", parsed_output=None, usage=SimpleNamespace(input_tokens=7, output_tokens=3))
    base.update(resp)
    return SimpleNamespace(messages=FakeMessages(SimpleNamespace(**base)))


def test_anthropic_llm_sends_structured_request():
    out = InvoiceDates(invoice_date="2026-11-03", due_date=None)
    client = client_returning(parsed_output=out)
    res = AnthropicLLM(client).extract(model="claude-haiku-5-5", system="sys", prompt="<invoice>INVOICE</invoice>", schema=InvoiceDates)
    kw = client.messages.kwargs
    assert kw["model"] == "claude-haiku-5-5" and kw["output_format"] is InvoiceDates
    assert "temperature" not in kw
    assert kw["system"] == "sys"
    assert kw["messages"] == [{"role": "user", "content": "<invoice>INVOICE</invoice>"}]
    assert res.output == out and (res.input_tokens, res.output_tokens) == (7, 3)


@pytest.mark.parametrize("resp", [{"stop_reason": "refusal"}, {"stop_reason": "max_tokens"}, {}])
def test_anthropic_llm_raises_on_unusable_response(resp):
    with pytest.raises(LLMError):
        AnthropicLLM(client_returning(**resp)).extract(model="m", system="s", prompt="t", schema=InvoiceDates)
