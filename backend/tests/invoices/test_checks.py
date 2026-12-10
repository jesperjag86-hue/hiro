"""The invoice checks (invoices/checks/) and what they do on the page, the card and in the
booking file: tax, commission, the policy in HIPPO, missing policies, duplicates, the
payment account, the due date."""

from __future__ import annotations

import csv
import io
from datetime import date

import pytest
from fastapi.testclient import TestClient

from invoices.checks import (
    RulesDefaults,
    check_commission,
    check_due,
    check_payment,
    check_policies,
    check_policy,
    check_tax,
    with_due,
    with_notes,
)
from service.api import create_service
from tests.service.test_runs import PDF, FakeHorizon, FakePipeline, answer, deliver, settings

RULES = RulesDefaults()
TAX = [{"country": r.country, "cover": r.cover, "rate_pct": r.rate_pct} for r in RULES.tax_rules]
RATES = [{"insurer": r.insurer, "cover": r.cover, "rate_pct": r.rate_pct} for r in RULES.commission_rates]


def line(policy, premium, cover="building", tax=0.0, **kw):
    return {"cover": cover, "description": "Bygning", "policy_number": policy, "premium": premium, "tax": tax,
            "amount": round(premium + tax, 2), "period_start": "2027-01-01", "period_end": "2027-12-31", **kw}


# ---- the checks one by one ----

def test_tax_per_country_and_cover():
    values = {"lines": [line("A", 1000.0, tax=11.0), line("B", 1000.0, tax=20.0), line(None, 45.0, "fee"),
                        line("C", 100.0, "cyber", tax=1.0)]}
    check = check_tax(values, "Denmark", TAX, RULES)
    assert check["status"] == "bad"
    assert [e["ok"] for e in check["lines"]] == [True, False, True, None]  # no Danish cyber rule: not checked
    assert "1 of 3 lines" in check["note"] and "1 not checked" in check["note"]
    sweden = check_tax({"lines": [line("M", 1000.0, "motor", tax=320.0)]}, "Sweden", TAX, RULES)
    assert sweden["status"] == "none"  # traffic premium tax: the invoice does not show the traffic part
    assert check_tax(values, "Norway", TAX, RULES)["status"] == "none"


def test_commission_from_the_most_specific_rate():
    values = {"currency": "DKK", "lines": [line("A", 1000.0), line("M", 1000.0, "motor"), line(None, 45.0, "fee")]}
    check = check_commission(values, "Tryg", RATES + [{"insurer": "Tryg", "cover": "motor", "rate_pct": 9.0}], RULES)
    assert [e["rate_pct"] for e in check["lines"]] == [12.5, 9.0, 0.0]
    assert check["expected"] == 215.0 and check["status"] == "ok" and "states none" in check["note"]
    # with the default motor rate (7.5 %) the agreed commission is 125 + 75 = 200
    wrong = {**values, "lines": values["lines"] + [line(None, -150.0, "other", description="Kurtage")]}
    assert check_commission(wrong, "Tryg", RATES, RULES)["status"] == "bad"
    right = {**values, "lines": values["lines"] + [line(None, -200.0, "other", description="Provision")]}
    check = check_commission(right, "Tryg", RATES, RULES)
    assert (check["status"], check["stated"], check["expected"]) == ("ok", 200.0, 200.0)


def test_each_line_against_the_policy_in_hippo():
    values = {"currency": "GBP", "lines": [line("P1", 1000.0), line("P2", 2450.0), line("P3", 10.0),
                                           line(None, 75.0, "fee")]}
    hippo = {"P1": [{"premium": 1000.0, "period_start": "2027-01-01", "period_end": "2027-12-31", "currency": "GBP"}],
             "P2": [{"premium": 2150.0, "period_start": "2027-01-01", "period_end": "2027-12-31", "currency": "GBP"}],
             "P3": []}
    check = check_policy(values, hippo, RULES)
    assert check["status"] == "bad"
    assert [e["ok"] for e in check["lines"]] == [True, False, None]
    assert check["lines"][1]["differences"] == ["premium 2,450.00, policy 2,150.00"]
    assert check["note"] == "1 line differs from the policy in HIPPO; 1 policy is not in HIPPO"
    assert check_policy(values, None, RULES)["status"] == "none"  # HIPPO not connected
    assert check_policy(values, {"P1": None, "P2": None, "P3": None}, RULES)["note"] == "HIPPO could not be reached"


def test_policies_missing_since_last_year_and_new_ones():
    last_year = [{"policy_number": p, "premium": 100.0, "policyholder": "Lindqvist Logistik AB"} for p in ("A", "B", "C")]
    last_year.append({"policy_number": "Z", "premium": 1.0, "policyholder": "Someone else AB"})
    values = {"customer": "Lindqvist Logistik AB", "lines": [line("A", 1.0), line("B", 1.0), line("N", 1.0)]}
    check = check_policies(values, "Länsförsäkringar", last_year, RULES)
    assert [m["policy_number"] for m in check["missing"]] == ["C"]  # not Z: another policyholder's
    assert check["new"] == ["N"] and check["status"] == "warn"


def test_the_payment_account_against_the_known_ones():
    known = [{"insurer": "Tryg", "account": "Reg.nr. 5301 Kontonr. 0244 118 734"}]
    assert check_payment({"payment_account": "5301 0244118734"}, "Tryg", known)["status"] == "ok"
    assert check_payment({"payment_account": "DK50 5301 0244 1187 34"}, "Tryg", known)["status"] == "ok"  # IBAN
    fraud = check_payment({"payment_account": "Reg.nr. 9999 Kontonr. 1234567"}, "Tryg", known)
    assert fraud["status"] == "bad" and "possible invoice fraud" in fraud["note"]
    assert check_payment({"payment_account": "x"}, "Codan", known)["status"] == "none"


@pytest.mark.parametrize("due, stored, status, note", [
    ("2026-12-01", False, "bad", "Overdue since 2026-12-01 (7 days)"),
    ("2026-12-09", False, "warn", "Due tomorrow"),
    ("2026-12-15", False, "warn", "Due in 7 days"),
    ("2026-12-16", False, "ok", "Due 2026-12-16 (in 8 days)"),
    ("2026-12-01", True, "ok", "Stored"),
])
def test_the_due_date(due, stored, status, note):
    check = check_due({"due_date": due}, stored, date(2026, 12, 8), RULES)
    assert check["status"] == status and check["note"].startswith(note)


def test_the_cards_line():
    line_ = with_notes("DKK 1.00, due 2026-12-01. Ready to approve.", ["Possible duplicate of a.pdf"])
    assert line_ == "DKK 1.00, due 2026-12-01. Possible duplicate of a.pdf. Needs a manual check."
    overdue = {"status": "bad", "note": "Overdue since 2026-12-01 (7 days) and not stored"}
    assert with_due(line_, overdue).startswith("⚠ Overdue since 2026-12-01 (7 days). DKK 1.00")


# ---- on the page, the card, and in the booking file ----

AVIVA_LINES = [line("PRP-55871-01", 18400.0, tax=2208.0), line("CYB-55871-07", 2450.0, "cyber", tax=294.0),
               line(None, 75.0, "fee")]


def aviva(**values):
    return answer(currency="GBP", issuer="Aviva Insurance Limited", customer="Ashcombe Hotels Ltd",
                  invoice_number="TM-INV-2026-55871", due_date="2026-12-01", total=23427.0,
                  payment_account="Sort code 30-94-57, account 61004418", lines=AVIVA_LINES, **values)


def fake_hippo(number):
    return {"PRP-55871-01": [{"premium": 18400.0, "currency": "GBP", "period_start": "2027-01-01",
                              "period_end": "2027-12-31"}],
            "CYB-55871-07": [{"premium": 2150.0, "currency": "GBP"}]}.get(number, [])


@pytest.fixture
def hiro(tmp_path):
    horizon = FakeHorizon()
    api = create_service(settings(tmp_path), read=FakePipeline(aviva()), send=horizon, start_worker=False,
                         hippo_lookup=fake_hippo)
    object.__setattr__(api.state.review, "today", lambda: date(2026, 12, 8))
    with TestClient(api) as client:
        yield client, api.state, horizon


def test_a_read_invoice_gets_every_check_and_the_card_says_what_needs_a_person(hiro):
    client, state, horizon = hiro
    deliver(client, [("aviva.pdf", PDF)])
    state.worker.run_once(wait=True)
    run = client.get("/api/runs").json()["runs"][0]
    checks = client.get(f"/api/runs/{run['id']}").json()["checks"]
    assert checks["payment"]["status"] == "bad"  # Aviva's known account (sample) is another one
    assert checks["policy"]["status"] == "bad"  # the cyber premium differs from HIPPO's
    assert checks["tax"]["status"] == "ok"  # IPT 12 %
    assert checks["commission"]["expected"] == round(18400 * 0.125 + 2450 * 0.15, 2)
    assert checks["duplicate"]["status"] == "ok"
    assert checks["due"]["status"] == "bad" and checks["status"] == "bad"
    card = horizon.updates(run["id"])[-1]["result"]
    assert card.startswith("⚠ Overdue since 2026-12-01 (7 days).")
    assert "Payment account differs from Aviva's known account" in card and "differs from the policy in HIPPO" in card
    assert card.endswith("Needs a manual check.")


def test_the_same_invoice_twice_is_a_duplicate(hiro):
    client, state, _ = hiro
    deliver(client, [("aviva.pdf", PDF)])
    deliver(client, [("aviva-again.pdf", PDF + b" another scan")])  # another PDF, the same invoice number
    state.worker.run_once(wait=True)
    runs = client.get("/api/runs").json()["runs"]
    dup = [client.get(f"/api/runs/{r['id']}").json()["checks"]["duplicate"] for r in runs]
    assert all(d["status"] == "bad" for d in dup)
    assert "the same invoice number TM-INV-2026-55871 from Aviva" in dup[0]["note"]


def test_due_warnings_go_to_the_card_once_a_day(hiro):
    client, state, horizon = hiro
    deliver(client, [("aviva.pdf", PDF)])
    state.worker.run_once(wait=True)
    run_id = client.get("/api/runs").json()["runs"][0]["id"]
    assert state.review.due_warnings() == []  # warned when it was read, today
    object.__setattr__(state.review, "today", lambda: date(2026, 12, 9))
    warned = state.review.due_warnings()
    assert len(warned) == 1 and warned[0][1].startswith("⚠ Overdue since 2026-12-01 (8 days).")
    assert state.review.due_warnings() == []  # once a day
    client.post(f"/api/runs/{run_id}/store", json={"by": "Anna"})
    object.__setattr__(state.review, "today", lambda: date(2026, 12, 10))
    assert state.review.due_warnings() == []  # stored: no more warnings


def test_the_booking_file_splits_commission_and_what_goes_to_the_insurer(hiro):
    client, state, _ = hiro
    deliver(client, [("aviva.pdf", PDF)])
    state.worker.run_once(wait=True)
    run_id = client.get("/api/runs").json()["runs"][0]["id"]
    assert client.get(f"/api/runs/{run_id}/booking.csv").status_code == 409  # not stored yet
    client.post(f"/api/runs/{run_id}/store", json={"by": "Anna Jensen"})
    r = client.get(f"/api/runs/{run_id}/booking.csv")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    rows = list(csv.DictReader(io.StringIO(r.text.lstrip("﻿")), delimiter=";"))
    assert [row["policy_number"] for row in rows] == ["PRP-55871-01", "CYB-55871-07", ""]
    first = rows[0]
    assert (first["insurer"], first["stored_by"], first["commission_pct"], first["commission"]) == (
        "Aviva", "Anna Jensen", "12.5", "2300.0")
    assert float(first["to_insurer"]) == 20608.0 - 2300.0
    everything = client.get("/api/bookings.csv").text
    assert everything.count("TM-INV-2026-55871") == 3


def test_the_rules_can_be_changed_and_every_change_is_logged(hiro):
    client, _, _ = hiro
    rules = client.get("/api/rules").json()
    assert any(r["country"] == "United Kingdom" and r["rate_pct"] == 12.0 for r in rules["tax_rules"])
    assert client.put("/api/rules/tax", json={"country": "Denmark", "cover": "motor", "rate_pct": 5}).status_code == 400
    rules = client.put("/api/rules/tax", json={"by": "Anna", "country": "Denmark", "cover": "motor", "rate_pct": 5}).json()
    assert rules["changes"][0]["item"] == "Denmark motor" and rules["changes"][0]["old_value"] == 4.2
    rules = client.put("/api/rules/tax", json={"by": "Anna", "country": "Denmark", "cover": "cyber", "rate_pct": ""}).json()
    assert any(r["cover"] == "cyber" and r["rate_pct"] is None for r in rules["tax_rules"])  # added, not checked
    rules = client.put("/api/rules/commission", json={"by": "Anna", "insurer": "Aviva", "cover": "*", "rate_pct": 11}).json()
    assert any(r["insurer"] == "Aviva" and r["rate_pct"] == 11 for r in rules["commission_rates"])
    rules = client.put("/api/rules/accounts", json={"by": "Anna", "insurer": "Aviva",
                                                    "account": "Sort code 30-94-57, account 61004418"}).json()
    assert len([a for a in rules["payment_accounts"] if a["insurer"] == "Aviva"]) == 2
    r = client.delete("/api/rules/accounts", params={"insurer": "Aviva", "account": "Sort code 30-94-57, account 61007720",
                                                     "by": "Anna"})
    assert r.status_code == 200 and r.json()["changes"][0]["field"] == "deleted"
