import dataclasses

import pytest

from pipeline.hashing import cache_key, canonical_json, params_hash
import hyperparams
from hyperparams import PipelineConfig as llm
from hyperparams import ParseParams


def pdf_input(char: str = "a") -> dict[str, str]:
    return {"pdf_sha256": char * 64}


def chain_keys(parse=None, dates=None, amounts=None, pdf=None):
    base = llm()
    parse, dates, amounts = parse or base.parse, dates or base.dates, amounts or base.amounts
    k_parse = cache_key(parse, pdf or pdf_input())
    return {
        "parse": k_parse,
        "dates": cache_key(dates, {"upstream": k_parse}),
        "amounts": cache_key(amounts, {"upstream": k_parse}),
    }


def test_canonical_json_is_order_independent_and_compact():
    assert canonical_json({"b": 1, "a": [1, 2]}) == '{"a":[1,2],"b":1}'
    assert canonical_json({"a": 1, "b": 2}) == canonical_json({"b": 2, "a": 1})


def test_same_config_same_key():
    assert chain_keys() == chain_keys()
    assert params_hash(llm().dates) == params_hash(llm().dates)
    assert len(chain_keys()["parse"]) == 16


@pytest.mark.parametrize("section", ["parse", "dates", "amounts"])
def test_any_field_change_gives_new_key(section):
    base = getattr(llm(), section)
    cls = type(base)
    base_key = cache_key(base, pdf_input())
    for f in dataclasses.fields(cls):
        value = getattr(base, f.name)
        if isinstance(value, bool):
            new = not value
        elif isinstance(value, float):
            new = value + 0.1
        else:
            new = f"{value}_changed"
        changed = dataclasses.replace(base, **{f.name: new})
        assert cache_key(changed, pdf_input()) != base_key, f"{cls.__name__}.{f.name} not in key"


def test_class_name_is_part_of_key():
    @dataclasses.dataclass(frozen=True)
    class Other:
        engine: str = "pymupdf"
        ocr: bool = False
        version: str = "1"

    assert cache_key(Other(), pdf_input()) != cache_key(ParseParams(), pdf_input())


def test_parser_change_changes_every_downstream_key():
    before = chain_keys()
    after = chain_keys(parse=dataclasses.replace(llm().parse, ocr=not llm().parse.ocr))
    assert all(before[n] != after[n] for n in before)


def test_amount_change_keeps_parse_and_dates():
    before = chain_keys()
    after = chain_keys(amounts=dataclasses.replace(llm().amounts, currency_default="EUR"))
    assert before["parse"] == after["parse"]
    assert before["dates"] == after["dates"]
    assert before["amounts"] != after["amounts"]


def test_prompt_edits_and_pdf_content_change_key():
    p = llm().dates
    edited = dataclasses.replace(p, system_prompt=p.system_prompt + " Be strict.")
    assert cache_key(p, {"upstream": "x"}) != cache_key(edited, {"upstream": "x"})
    assert cache_key(p, {"upstream": "x"}) != cache_key(dataclasses.replace(p, prompt="{text}"), {"upstream": "x"})
    parse = llm().parse
    assert cache_key(parse, pdf_input("a")) != cache_key(parse, pdf_input("b"))


def test_load_config_is_the_class_defaults():
    from pipeline.app import load_config
    assert load_config(hyperparams) == hyperparams.PipelineConfig()


def test_llm_config_uses_the_node_class_defaults():
    cfg = llm()
    assert cfg.parse == hyperparams.ParseParams() and cfg.parse.engine == "llamaparse"
    assert cfg.dates == hyperparams.DateParams() and cfg.amounts == hyperparams.AmountParams()
    assert cfg.dates.provider == cfg.amounts.provider == "gemini"
    assert (cfg.dates.model, cfg.amounts.model) == ("gemma-4-31b-it", "gemini-3.5-flash-lite")
