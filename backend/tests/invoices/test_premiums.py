"""The premium index: each policy's premium increase against its insurer's range (invoices/premiums.py)."""

from __future__ import annotations

from fastapi.testclient import TestClient

from dummy_data.insurance import insurance_specs, last_year_premiums
from invoices.premiums import PremiumIndexDefaults, check_premiums, find_insurer, with_premium_note
from service.api import create_service
from database import RunStore
from tests.service.test_runs import PDF, FakeHorizon, FakePipeline, answer, deliver, hiro, settings  # noqa: F401 (hiro: fixture)

INDEX = PremiumIndexDefaults()
INSURERS = [{"name": i.name, "aliases": list(i.aliases), "increase_min_pct": i.increase_min_pct,
             "increase_max_pct": i.increase_max_pct} for i in INDEX.insurers]


def line(policy, premium, cover="motor"):
    return {"cover": cover, "policy_number": policy, "premium": premium}


def test_insurers_are_found_by_their_names_on_the_invoice_as_whole_words():
    assert find_insurer("Tryg Forsikring A/S", INSURERS)["name"] == "Tryg"
    assert find_insurer("Trygg-Hansa Försäkring", INSURERS)["name"] == "Trygg-Hansa"  # not Tryg
    assert find_insurer("AVIVA INSURANCE LIMITED", INSURERS)["name"] == "Aviva"
    assert find_insurer("Kystlinje Forsikring A/S", INSURERS) is None
    assert find_insurer(None, INSURERS) is None


def test_each_policy_is_green_within_the_range_and_red_outside():
    last = {("Tryg", "A"): {"premium": 1000.0}, ("Tryg", "B"): {"premium": 1000.0}, ("Tryg", "C"): {"premium": 1000.0}}
    values = {"issuer": "Tryg Forsikring A/S", "lines": [
        line("A", 1045.0),  # +4.5 %: within 3-6 %
        line("B", 1120.0),  # +12 %: outside
        line("C", 1020.0),  # +2 %: below the range is outside too
        line(None, 45.0, "fee"),  # not checked
        line("A", -50.0, "discount"),  # not checked
        line("D", 500.0),  # no premium from last year
    ]}
    check = check_premiums(values, INSURERS, last, INDEX)
    assert (check["insurer"], check["increase_min_pct"], check["increase_max_pct"]) == ("Tryg", 3.0, 6.0)
    by_policy = {e["policy_number"]: e for e in check["lines"]}
    assert by_policy["A"]["within"] is True and by_policy["A"]["increase_pct"] == 4.5
    assert by_policy["B"]["within"] is False and by_policy["C"]["within"] is False
    assert by_policy["D"]["within"] is None and by_policy["D"]["last_year"] is None
    assert [e["line"] for e in check["lines"]] == [0, 1, 2, 5]  # places in values.lines
    assert (check["checked"], check["outside"], check["ok"]) == (3, 2, False)
    assert "1 without a premium from 2026" in check["note"]


def test_the_ends_of_the_range_count_as_within():
    last = {("Tryg", "A"): {"premium": 1000.0}, ("Tryg", "B"): {"premium": 1000.0}}
    check = check_premiums({"issuer": "Tryg", "lines": [line("A", 1030.0), line("B", 1060.0)]}, INSURERS, last, INDEX)
    assert check["ok"] is True


def test_unknown_insurers_and_invoices_without_policies():
    unknown = check_premiums({"issuer": "Acme AB", "lines": [line("A", 10.0)]}, INSURERS, {}, INDEX)
    assert unknown["ok"] is None and "not in the premium index" in unknown["note"]
    assert check_premiums({"issuer": "Tryg", "lines": [line(None, 1.0, "item")]}, INSURERS, {}, INDEX) is None
    assert check_premiums({"total": 10.0}, INSURERS, {}, INDEX) is None


def test_the_cards_line_says_when_premiums_rose_outside_the_index():
    red = {"ok": False, "outside": 2, "insurer": "Tryg"}
    assert with_premium_note("DKK 1,000.00, due 2027-01-02. Ready to approve.", red) == (
        "DKK 1,000.00, due 2027-01-02. 2 premiums rose outside Tryg's index. Needs a manual check.")
    assert with_premium_note("X. Ready to approve.", {"ok": True}) == "X. Ready to approve."
    assert with_premium_note("X. Ready to approve.", None) == "X. Ready to approve."


def test_the_store_keeps_ranges_and_premiums_set_by_hand(tmp_path):
    store = RunStore(f"sqlite:///{tmp_path}/runs.db")
    assert store.add_insurers(INDEX.insurers, 2026) == len(INDEX.insurers)
    with store.engine.begin() as c:
        c.execute(store.t.insurers.update().where(store.t.insurers.c.name == "Tryg").values(increase_max_pct=4.0))
    assert store.add_insurers(INDEX.insurers, 2026) == 0  # nothing new: Tryg's range stays as set
    assert next(i for i in store.insurers(2026) if i["name"] == "Tryg")["increase_max_pct"] == 4.0
    rows = last_year_premiums()
    assert store.add_last_year_premiums(rows) == len(rows)
    assert store.add_last_year_premiums(rows) == 0
    assert len(store.last_year_premiums(2026, "Aviva")) == 7


def test_the_sample_invoices_two_green_and_one_red(tmp_path):
    store = RunStore(f"sqlite:///{tmp_path}/runs.db")
    store.add_insurers(INDEX.insurers, INDEX.index_year)
    store.add_last_year_premiums(last_year_premiums())
    results = {}
    for spec in insurance_specs():
        expected = spec.expected()
        check = store.premium_check(expected.get("values", expected), INDEX)
        results[check["insurer"]] = (check["ok"], check["outside"])
    assert results == {"Tryg": (True, 0), "Länsförsäkringar": (False, 1), "Aviva": (True, 0)}


def test_a_read_premium_invoice_gets_its_check_and_the_card_says_so(tmp_path):
    lines = [line("FOR-118450", 28750.0), line("FOR-118451", 27980.0), line(None, 39.0, "fee")]
    pipeline = FakePipeline(answer(currency="SEK", issuer="Länsförsäkringar AB", lines=lines))
    horizon = FakeHorizon()
    api = create_service(settings(tmp_path), read=pipeline, send=horizon, start_worker=False)  # demo: samples stored
    with TestClient(api) as client:
        deliver(client, [("premieavi.pdf", PDF)])
        api.state.worker.run_once(wait=True)
        run = client.get("/api/runs").json()["runs"][0]
        check = run["result"]["premium_check"]
        assert (check["insurer"], check["checked"], check["outside"], check["ok"]) == ("Länsförsäkringar", 2, 1, False)
        assert "1 premium rose outside Länsförsäkringar's index." in run["result"]["summary"]
        assert run["result"]["summary"].endswith("Needs a manual check.")
        premiums = client.get("/api/premiums").json()
        assert premiums["index_year"] == 2026 and premiums["next_year"] == 2027
        assert any(i["name"] == "Codan" for i in premiums["insurers"])
        assert len(premiums["last_year_premiums"]) == len(last_year_premiums())


def test_an_ordinary_invoice_has_no_premium_check(hiro):
    client, state, _, _ = hiro
    deliver(client, [("a.pdf", PDF)])
    state.worker.run_once(wait=True)
    assert "premium_check" not in client.get("/api/runs").json()["runs"][0]["result"]
