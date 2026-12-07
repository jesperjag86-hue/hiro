import dataclasses

import pytest

from pipeline.hashing import cache_key, canonical_json, params_hash
from pipeline.hyperparams import AmountParams, DateParams, ParseParams, config_from_dict, load_config

PDF = {"pdf_sha256": "a" * 64}


def chain_keys(parse=ParseParams(), dates=DateParams(), amounts=AmountParams(), pdf=PDF):
    k_parse = cache_key(parse, pdf)
    return {
        "parse": k_parse,
        "dates": cache_key(dates, {"upstream": k_parse}, "dates prompt"),
        "amounts": cache_key(amounts, {"upstream": k_parse}, "amounts prompt"),
    }


def test_canonical_json_is_order_independent_and_compact():
    assert canonical_json({"b": 1, "a": [1, 2]}) == '{"a":[1,2],"b":1}'
    assert canonical_json({"a": 1, "b": 2}) == canonical_json({"b": 2, "a": 1})


def test_same_config_same_key():
    assert chain_keys() == chain_keys()
    assert params_hash(DateParams()) == params_hash(DateParams())
    assert len(chain_keys()["parse"]) == 16


@pytest.mark.parametrize("cls", [ParseParams, DateParams, AmountParams])
def test_any_field_change_gives_new_key(cls):
    base = cls()
    base_key = cache_key(base, PDF)
    for f in dataclasses.fields(cls):
        value = getattr(base, f.name)
        if isinstance(value, bool):
            new = not value
        elif isinstance(value, float):
            new = value + 0.1
        else:
            new = f"{value}_changed"
        changed = dataclasses.replace(base, **{f.name: new})
        assert cache_key(changed, PDF) != base_key, f"{cls.__name__}.{f.name} not in key"


def test_class_name_is_part_of_key():
    @dataclasses.dataclass(frozen=True)
    class Other:
        engine: str = "pymupdf"
        ocr: bool = False
        version: str = "1"

    assert cache_key(Other(), PDF) != cache_key(ParseParams(), PDF)


def test_parser_change_changes_every_downstream_key():
    before = chain_keys()
    after = chain_keys(parse=ParseParams(version="2"))
    assert all(before[n] != after[n] for n in before)


def test_amount_change_keeps_parse_and_dates():
    before = chain_keys()
    after = chain_keys(amounts=AmountParams(currency_default="EUR"))
    assert before["parse"] == after["parse"]
    assert before["dates"] == after["dates"]
    assert before["amounts"] != after["amounts"]


def test_prompt_text_and_pdf_content_change_key():
    p = DateParams()
    assert cache_key(p, {"upstream": "x"}, "v1") != cache_key(p, {"upstream": "x"}, "v1 edited")
    assert cache_key(ParseParams(), PDF) != cache_key(ParseParams(), {"pdf_sha256": "b" * 64})


def test_yaml_loading(tmp_path):
    cfg_file = tmp_path / "c.yaml"
    cfg_file.write_text("amounts:\n  currency_default: EUR\nrun:\n  max_concurrency: 2\n")
    cfg = load_config(cfg_file)
    assert cfg.amounts.currency_default == "EUR"
    assert cfg.dates == DateParams()
    assert cfg.run.max_concurrency == 2


def test_yaml_rejects_unknown_keys():
    with pytest.raises(ValueError):
        config_from_dict({"dates": {"modle": "typo"}})
    with pytest.raises(ValueError):
        config_from_dict({"vat": {}})


def test_shipped_configs_load():
    from pathlib import Path

    for f in (Path(__file__).resolve().parent.parent / "configs").glob("*.yaml"):
        load_config(f)
