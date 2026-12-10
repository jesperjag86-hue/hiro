"""Before and when storing: corrections, the letter to the policyholder, storing premiums for
next year, and editing the premium index (invoices/review.py, corrections.py, letters.py)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from invoices.corrections import CorrectionError, CorrectionRules, apply_corrections, parse_value
from service.api import create_service
from tests.service.test_runs import PDF, FakeHorizon, FakePipeline, answer, deliver, settings

RULES = CorrectionRules()


def line(policy, premium, cover="motor", tax=0.0, start="2027-01-01"):
    return {"cover": cover, "description": "Fordonsförsäkring, lastbil", "policy_number": policy,
            "insured_object": "Volvo FH 500, ABC 123", "period_start": start, "period_end": "2027-12-31",
            "premium": premium, "tax": tax, "amount": round(premium + tax, 2), "calculated": round(premium + tax, 2),
            "line_ok": True}


# Länsförsäkringar: FOR-118450 rose 12 % (outside 2.5-5.5 %), FOR-118451 4 % (within)
LINES = [line("FOR-118450", 28750.0), line("FOR-118451", 27980.0), line(None, 39.0, "fee", start=None)]


def premium_answer(**values):
    return answer(currency="SEK", issuer="Länsförsäkringar AB", customer="Lindqvist Logistik AB",
                  invoice_number="4410-2026-883", total=56769.0, lines=LINES, lines_total=56769.0, difference=0.0,
                  adds_up=True, **values)


@pytest.fixture
def hiro(tmp_path):
    horizon, pipeline = FakeHorizon(), FakePipeline(premium_answer())
    api = create_service(settings(tmp_path), read=pipeline, send=horizon, start_worker=False)
    with TestClient(api) as client:
        deliver(client, [("premieavi.pdf", PDF)])
        api.state.worker.run_once(wait=True)
        run_id = client.get("/api/runs").json()["runs"][0]["id"]
        yield client, api.state, horizon, run_id


# ---- corrections ----

def test_values_are_parsed_as_typed():
    assert parse_value("total", "1.234,56", RULES) == 1234.56
    assert parse_value("total", "1,234.56", RULES) == 1234.56
    assert parse_value("lines.0.premium", "12 500,00", RULES) == 12500.0
    assert parse_value("due_date", "2027-01-02", RULES) == "2027-01-02"
    assert parse_value("customer", "  Acme  ", RULES) == "Acme"
    assert parse_value("total", "", RULES) is None
    for field, value in (("total", "abc"), ("due_date", "2/1/27"), ("lines_total", "1"), ("lines.0.cover", "x")):
        with pytest.raises(CorrectionError):
            parse_value(field, value, RULES)


def test_after_a_correction_the_lines_are_summed_again():
    values = {"total": 100.0, "lines_total": 90.0, "difference": -10.0, "adds_up": False,
              "lines": [{"premium": 50.0, "tax": 0.0, "amount": 50.0}, {"premium": 50.0, "tax": 0.0, "amount": 40.0}]}
    fixed, read = apply_corrections(values, [{"field": "lines.1.amount", "new_value": 50.0}], RULES)
    assert fixed["lines_total"] == 100.0 and fixed["adds_up"] is True and fixed["lines"][1]["line_ok"] is True
    assert read == {"lines.1.amount": 40.0}
    assert values["lines"][1]["amount"] == 40.0  # the read itself is not changed


def test_a_correction_changes_the_check_and_the_card_but_never_the_read(hiro):
    client, state, horizon, run_id = hiro
    run = client.get(f"/api/runs/{run_id}").json()
    assert run["result"]["premium_check"]["ok"] is False and run["corrected"] is None
    assert client.post(f"/api/runs/{run_id}/corrections", json={"changes": [{"field": "total", "value": 1}]}
                       ).status_code == 400  # no name
    r = client.post(f"/api/runs/{run_id}/corrections",
                    json={"by": "Anna Jensen", "changes": [{"field": "lines.0.premium", "value": "27.000,00"}]})
    assert r.status_code == 200, r.text
    run = r.json()
    assert run["corrections"][0]["field"] == "lines.0.premium" and run["corrections"][0]["corrected_by"] == "Anna Jensen"
    assert run["corrections"][0]["read_value"] == 28750.0
    assert run["corrected"]["values"]["lines"][0]["premium"] == 27000.0
    assert run["corrected"]["premium_check"]["ok"] is True  # +5.2 %: within now
    assert run["result"]["values"]["lines"][0]["premium"] == 28750.0  # the read is kept as it was
    state.worker.run_once(wait=True)
    card = horizon.updates(run_id)[-1]["result"]
    assert card == run["corrected"]["summary"] and "outside" not in card
    assert "The lines do not add up" in card  # the premium changed, its amount did not
    assert run["letter_draft"] is None  # nothing outside the index any more
    # the same value again is not a new correction
    again = client.post(f"/api/runs/{run_id}/corrections",
                        json={"by": "Anna Jensen", "changes": [{"field": "lines.0.premium", "value": 27000}]}).json()
    assert len(again["corrections"]) == 1


def test_a_stored_run_cannot_be_corrected(hiro):
    client, _, _, run_id = hiro
    client.post(f"/api/runs/{run_id}/store", json={"by": "Anna"})
    r = client.post(f"/api/runs/{run_id}/corrections", json={"by": "Anna", "changes": [{"field": "total", "value": 1}]})
    assert r.status_code == 409


def test_accuracy_counts_the_stored_runs_that_needed_a_correction(hiro):
    client, _, _, run_id = hiro
    client.post(f"/api/runs/{run_id}/corrections", json={"by": "A", "changes": [{"field": "lines.1.tax", "value": 5}]})
    assert client.get("/api/accuracy").json()["stored_runs"] == 0
    client.post(f"/api/runs/{run_id}/store", json={"by": "A"})
    accuracy = client.get("/api/accuracy").json()
    assert accuracy["stored_runs"] == 1 and accuracy["corrected_runs"] == 1
    assert accuracy["fields"] == [{"field": "lines.tax", "corrected_runs": 1, "right_pct": 0.0}]


# ---- the letter ----

def test_a_red_index_drafts_a_letter_in_the_insurers_language(hiro):
    client, _, _, run_id = hiro
    run = client.get(f"/api/runs/{run_id}", params={"by": "Peter Holm"}).json()
    letter = run["letter_draft"]
    assert letter["language"] == "sv"
    assert "4410-2026-883" in letter["subject"]
    assert letter["text"].startswith("Hej Lindqvist Logistik AB,")
    assert "FOR-118450" in letter["text"] and "+12 %" in letter["text"]
    assert "28\u00a0750,00" in letter["text"] and "2,5–5,5 %" in letter["text"]  # Swedish numbers
    assert "FOR-118451" not in letter["text"]  # within the index: not mentioned
    assert letter["text"].endswith("Peter Holm")
    r = client.post(f"/api/runs/{run_id}/letter", json={"by": "Peter Holm", "subject": letter["subject"],
                                                        "text": letter["text"] + "\nPS"})
    sent = r.json()["letters"]
    assert len(sent) == 1 and sent[0]["sent_by"] == "Peter Holm" and sent[0]["text"].endswith("PS")
    assert client.post(f"/api/runs/{run_id}/letter", json={"by": "P", "subject": "", "text": ""}).status_code == 400


# ---- storing: next year's premiums ----

def test_storing_a_premium_invoice_keeps_its_premiums_for_next_year(hiro):
    client, state, horizon, run_id = hiro
    client.post(f"/api/runs/{run_id}/corrections",
                json={"by": "Anna", "changes": [{"field": "lines.0.premium", "value": 27000}]})
    run = client.post(f"/api/runs/{run_id}/store", json={"by": "Anna Jensen"}).json()
    assert run["status"] == "STORED" and run["stored_by"] == "Anna Jensen"
    state.worker.run_once(wait=True)
    assert horizon.updates(run_id)[-1] == {"status": "DONE", "completedBy": "Anna Jensen"}
    index = client.get("/api/premiums").json()
    next_year = {p["policy_number"]: p for p in index["next_year_premiums"]}
    assert set(next_year) == {"FOR-118450", "FOR-118451"}  # not the fee
    assert next_year["FOR-118450"]["premium"] == 27000.0  # the corrected value
    assert next_year["FOR-118450"]["year"] == 2027 and next_year["FOR-118450"]["insurer"] == "Länsförsäkringar"
    added = [c for c in index["changes"] if c["source"] == f"run {run_id}"]
    assert len(added) == 2 and added[0]["changed_by"] == "Anna Jensen"
    # a demo reset forgets them with the runs; the samples (typed in) stay
    client.post("/demo/reset", headers={"x-demo-token": "demo"})
    after = client.get("/api/premiums").json()
    assert after["next_year_premiums"] == [] and len(after["last_year_premiums"]) > 0


# ---- editing the index ----

def test_the_index_can_be_edited_and_every_change_is_logged(hiro):
    client, _, _, _ = hiro
    url = "/api/premiums/insurers/Tryg"
    assert client.put(url, json={"increase_min_pct": 3, "increase_max_pct": 7}).status_code == 400  # no name
    assert client.put(url, json={"by": "A", "increase_min_pct": 8, "increase_max_pct": 7}).status_code == 400
    assert client.put(url, json={"by": "A", "increase_min_pct": "x", "increase_max_pct": 7}).status_code == 400
    index = client.put(url, json={"by": "Anna", "increase_min_pct": 4, "increase_max_pct": 7.5}).json()
    tryg = next(i for i in index["insurers"] if i["name"] == "Tryg")
    assert (tryg["increase_min_pct"], tryg["increase_max_pct"]) == (4.0, 7.5)
    change = index["changes"][0]
    assert (change["item"], change["field"], change["old_value"], change["new_value"], change["changed_by"]) == (
        "Tryg 2026", "increase_max_pct", 6.0, 7.5, "Anna")
    index = client.put("/api/premiums/insurers/Protector", json={
        "by": "Anna", "increase_min_pct": 2, "increase_max_pct": 4, "country": "Denmark",
        "aliases": ["Protector Forsikring"]}).json()
    assert any(i["name"] == "Protector" for i in index["insurers"])

    policy = {"by": "Peter", "insurer": "Tryg", "policy_number": "99-1", "premium": "1000", "currency": "DKK"}
    index = client.put("/api/premiums/policies", json=policy).json()
    assert any(p["policy_number"] == "99-1" and p["premium"] == 1000.0 for p in index["last_year_premiums"])
    index = client.put("/api/premiums/policies", json={**policy, "premium": 1100}).json()
    assert index["changes"][0]["field"] == "premium" and index["changes"][0]["old_value"] == 1000.0
    assert client.put("/api/premiums/policies", json={**policy, "premium": -1}).status_code == 400
    r = client.delete("/api/premiums/policies/Tryg/99-1/2026", params={"by": "Peter"})
    assert r.status_code == 200 and r.json()["changes"][0]["field"] == "deleted"
    assert client.delete("/api/premiums/policies/Tryg/99-1/2026", params={"by": "Peter"}).status_code == 404


def test_numbers_in_each_language():
    from invoices.letters import _number
    assert (_number(25669.64, "en"), _number(25669.64, "da"), _number(25669.64, "sv")) == (
        "25,669.64", "25.669,64", "25\u00a0669,64")
    assert (_number(2.5, "en", -1), _number(2.5, "da", -1)) == ("2.5", "2,5")
