"""The checks of a read invoice, besides the premium index (runs/premiums.py):

    tax         each line's tax against the country's rate for its cover (tax_rules)
    commission  the broker's expected commission per line (commission_rates); compared with
                a commission line on the invoice when there is one
    policy      each line against the policy HIPPO stored (premium, period, currency)
    policies    policies billed last year (last_year_premiums) that are missing now
    duplicate   the same PDF, or the same insurer and invoice number, in another run
    payment     the payment account against the insurer's known accounts (payment_accounts)
    due         the payment date: due soon or overdue while the result is not stored

Each check is {"status": ok | bad | warn | none, "note": one line, ...details}; "bad" and
"warn" need a person, "none" means it could not be checked (the note says why). The rules
the checks use live in HIRO's database and start from RulesDefaults; the defaults are
EXAMPLES to replace with the real figures (tax adviser, broker agreements, insurers).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any


@dataclass(frozen=True)
class TaxRule:
    country: str
    cover: str
    rate_pct: float | None  # None: the tax cannot be checked from the invoice
    note: str = ""


@dataclass(frozen=True)
class CommissionRate:
    insurer: str  # "*": every insurer
    cover: str  # "*": every cover
    rate_pct: float


@dataclass(frozen=True)
class PaymentAccount:
    insurer: str
    account: str
    note: str = ""


def _tax(country: str, rates: dict[str, float | None], note: str = "") -> list[TaxRule]:
    return [TaxRule(country, cover, rate, note) for cover, rate in rates.items()]


@dataclass(frozen=True)
class RulesDefaults:
    """What a new database starts with. Replace them with the real figures on the /rules page."""

    tax_rules: tuple[TaxRule, ...] = field(default_factory=lambda: tuple(
        # Denmark: damage insurance tax 1.1 % (skadesforsikringsafgift). The motor rate is an
        # example matching the sample invoice: verify it with your tax adviser.
        _tax("Denmark", {"building": 1.1, "contents": 1.1, "liability": 1.1, "business_interruption": 1.1,
                         "cargo": 1.1, "discount": 1.1, "motor": 4.2, "workers_compensation": 0.0, "fee": 0.0})
        # Sweden: no tax on most covers; vehicles carry the traffic premium tax on the traffic
        # part of the premium only, which the invoice does not show: not checked.
        + _tax("Sweden", {"building": 0.0, "contents": 0.0, "liability": 0.0, "business_interruption": 0.0,
                          "cargo": 0.0, "discount": 0.0, "fee": 0.0, "motor": None},
               "motor: traffic premium tax on the traffic part only, not shown on the invoice")
        # United Kingdom: Insurance Premium Tax, standard rate 12 %.
        + _tax("United Kingdom", {c: 12.0 for c in ("building", "contents", "liability", "business_interruption",
                                                    "cargo", "motor", "cyber", "discount")} | {"fee": 0.0})
    ))
    commission_rates: tuple[CommissionRate, ...] = field(default_factory=lambda: (
        # EXAMPLES of a broker's agreed commission, in percent of the premium before tax.
        CommissionRate("*", "*", 10.0),
        CommissionRate("*", "building", 12.5), CommissionRate("*", "contents", 12.5),
        CommissionRate("*", "liability", 12.5), CommissionRate("*", "business_interruption", 12.5),
        CommissionRate("*", "cyber", 15.0), CommissionRate("*", "motor", 7.5),
        CommissionRate("*", "workers_compensation", 5.0), CommissionRate("*", "fee", 0.0),
    ))
    payment_accounts: tuple[PaymentAccount, ...] = field(default_factory=lambda: (
        # The sample insurers' accounts as on the sample invoices, except Aviva's: its invoice
        # names another account, which the payment check shows as a possible fraud.
        PaymentAccount("Tryg", "Reg.nr. 5301 Kontonr. 0244 118 734", "sample"),
        PaymentAccount("Länsförsäkringar", "Bankgiro 5050-1188", "sample"),
        PaymentAccount("Aviva", "Sort code 30-94-57, account 61007720", "sample"),
    ))
    currency_country: dict[str, str] = field(default_factory=lambda: {
        "DKK": "Denmark", "SEK": "Sweden", "GBP": "United Kingdom", "NOK": "Norway"})
    commission_words: tuple[str, ...] = ("commission", "brokerage", "kurtage", "provision", "courtage")
    not_policies: tuple[str, ...] = ("fee", "discount", "item")
    tax_tolerance: float = 0.02  # tax this close to the rate's amount is right (rounding)
    premium_tolerance: float = 0.5  # a premium this close to HIPPO's is the same
    due_warning_days: int = 7  # due within this many days: warn


def status_of(statuses: list[str]) -> str:
    """The overall status: bad over warn over ok; none when nothing was checked."""
    for s in ("bad", "warn", "ok"):
        if s in statuses:
            return s
    return "none"


def _num(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _lines(values: dict[str, Any]) -> list[dict[str, Any]]:
    lines = values.get("lines")
    return [line for line in lines if isinstance(line, dict)] if isinstance(lines, list) else []


def country_of(values: dict[str, Any], insurer: dict[str, Any] | None, rules: RulesDefaults) -> str | None:
    """The country whose tax applies: the insurer's, else the currency's."""
    country = (insurer or {}).get("country")
    if country and country not in ("Nordic",):
        return country
    return rules.currency_country.get(str(values.get("currency") or ""))


# ---- tax ----
def check_tax(values: dict[str, Any], country: str | None, tax_rules: list[dict[str, Any]],
              rules: RulesDefaults) -> dict[str, Any]:
    lines = _lines(values)
    if not lines:
        return {"status": "none", "note": "No lines to check", "lines": []}
    by_cover = {r["cover"]: r for r in tax_rules if r["country"] == country}
    if not by_cover:
        return {"status": "none", "note": f"No tax rules for {country or 'this country'}", "lines": []}
    out, wrong, unchecked = [], 0, 0
    for i, line in enumerate(lines):
        rule = by_cover.get(str(line.get("cover") or ""))
        premium, tax = _num(line.get("premium")), _num(line.get("tax"))
        entry: dict[str, Any] = {"line": i, "cover": line.get("cover"), "rate_pct": None, "expected": None,
                                 "tax": tax, "ok": None}
        if rule is None or rule["rate_pct"] is None or premium is None or tax is None:
            unchecked += 1
        else:
            expected = round(premium * rule["rate_pct"] / 100, 2)
            ok = abs(expected - tax) <= rules.tax_tolerance
            entry.update(rate_pct=rule["rate_pct"], expected=expected, ok=ok)
            wrong += 0 if ok else 1
        out.append(entry)
    checked = len(lines) - unchecked
    if checked == 0:
        return {"status": "none", "note": f"No line's tax can be checked with {country}'s rules", "lines": out}
    note = (f"Tax right on all {checked} lines checked ({country})" if not wrong
            else f"Tax differs from {country}'s rate on {wrong} of {checked} lines")
    if unchecked:
        note += f"; {unchecked} not checked"
    return {"status": "bad" if wrong else "ok", "note": note, "lines": out}


# ---- commission ----
def commission_rate(insurer: str | None, cover: str | None, rates: list[dict[str, Any]]) -> float | None:
    """The most specific rate: insurer and cover, insurer, cover, then the default."""
    table = {(r["insurer"], r["cover"]): r["rate_pct"] for r in rates}
    for key in ((insurer, cover), (insurer, "*"), ("*", cover), ("*", "*")):
        if key in table:
            return float(table[key])
    return None


def check_commission(values: dict[str, Any], insurer: str | None, rates: list[dict[str, Any]],
                     rules: RulesDefaults) -> dict[str, Any]:
    lines = _lines(values)
    words = re.compile("|".join(rules.commission_words), re.IGNORECASE)
    stated_lines = [i for i, l in enumerate(lines) if words.search(str(l.get("description") or ""))]
    out, total = [], 0.0
    for i, line in enumerate(lines):
        premium = _num(line.get("premium"))
        if i in stated_lines or premium is None or line.get("cover") == "item":
            continue
        rate = commission_rate(insurer, line.get("cover"), rates)
        if rate is None:
            continue
        commission = round(premium * rate / 100, 2)
        total += commission
        out.append({"line": i, "cover": line.get("cover"), "rate_pct": rate, "commission": commission})
    if not out:
        return {"status": "none", "note": "No premium lines to work out a commission for", "lines": [],
                "expected": None, "stated": None}
    total = round(total, 2)
    currency = values.get("currency") or ""
    result = {"lines": out, "expected": total, "stated": None, "currency": currency}
    if stated_lines:
        stated = round(sum(abs(_num(lines[i].get("amount")) or 0.0) for i in stated_lines), 2)
        ok = abs(stated - total) <= max(1.0, total * 0.005)
        result.update(stated=stated, status="ok" if ok else "bad",
                      note=(f"Commission {currency} {stated:,.2f} as agreed" if ok else
                            f"Commission on the invoice {currency} {stated:,.2f}, agreed {currency} {total:,.2f}"))
    else:
        result.update(status="ok", note=f"Expected commission {currency} {total:,.2f} (the invoice states none)")
    return result


# ---- the policy in HIPPO ----
def check_policy(values: dict[str, Any], hippo: dict[str, list[dict[str, Any]]] | None,
                 rules: RulesDefaults) -> dict[str, Any]:
    """hippo: policy number -> the records HIPPO has for it (None: HIPPO not configured)."""
    if hippo is None:
        return {"status": "none", "note": "HIPPO is not connected (HIPPO_URL)", "lines": []}
    lines = [(i, l) for i, l in enumerate(_lines(values))
             if l.get("policy_number") and l.get("cover") not in rules.not_policies]
    if not lines:
        return {"status": "none", "note": "No policy lines", "lines": []}
    out, differ, missing, unreachable = [], 0, 0, 0
    for i, line in lines:
        number = str(line["policy_number"])
        records = hippo.get(number)
        entry: dict[str, Any] = {"line": i, "policy_number": number, "found": None, "differences": [], "ok": None}
        if records is None:
            unreachable += 1
        elif not records:
            entry["found"] = False
            missing += 1
        else:
            policy = records[0]
            diffs = []
            premium, stored = _num(line.get("premium")), _num(policy.get("premium"))
            if premium is not None and stored is not None and abs(premium - stored) > rules.premium_tolerance:
                diffs.append(f"premium {premium:,.2f}, policy {stored:,.2f}")
            for key in ("period_start", "period_end"):
                if line.get(key) and policy.get(key) and line[key] != policy[key]:
                    diffs.append(f"{key.replace('_', ' ')} {line[key]}, policy {policy[key]}")
            if values.get("currency") and policy.get("currency") and values["currency"] != policy["currency"]:
                diffs.append(f"currency {values['currency']}, policy {policy['currency']}")
            entry.update(found=True, differences=diffs, ok=not diffs, policy_premium=stored)
            differ += 1 if diffs else 0
        out.append(entry)
    if unreachable == len(lines):
        return {"status": "none", "note": "HIPPO could not be reached", "lines": out}
    parts = []
    if differ:
        parts.append(f"{differ} {'line differs' if differ == 1 else 'lines differ'} from the policy in HIPPO")
    if missing:
        parts.append(f"{missing} {'policy is' if missing == 1 else 'policies are'} not in HIPPO")
    if unreachable:
        parts.append(f"{unreachable} not checked (HIPPO could not be reached)")
    status = "bad" if differ else "warn" if missing else "ok"
    return {"status": status, "note": "; ".join(parts) or f"All {len(lines)} lines match the policies in HIPPO",
            "lines": out}


# ---- policies missing since last year ----
def check_policies(values: dict[str, Any], insurer: str | None, last_year: list[dict[str, Any]],
                   rules: RulesDefaults) -> dict[str, Any]:
    """last_year: the insurer's premiums from last year. The policyholder's policies last year
    are those of the policyholder(s) the invoice's policies belonged to."""
    if not insurer:
        return {"status": "none", "note": "The insurer is not in the premium index", "missing": [], "new": []}
    on_invoice = {str(l["policy_number"]) for l in _lines(values)
                  if l.get("policy_number") and l.get("cover") not in rules.not_policies}
    if not on_invoice:
        return {"status": "none", "note": "No policy lines", "missing": [], "new": []}
    known = {r["policy_number"]: r for r in last_year}
    customer = str(values.get("customer") or "").strip().casefold()
    holders = {str(known[p]["policyholder"] or "").casefold() for p in on_invoice if p in known}
    if customer:
        holders.add(customer)
    holders.discard("")
    theirs = [r for r in last_year if str(r.get("policyholder") or "").casefold() in holders]
    missing = [{"policy_number": r["policy_number"], "premium": r["premium"], "currency": r.get("currency"),
                "description": r.get("description")} for r in theirs if r["policy_number"] not in on_invoice]
    new = sorted(p for p in on_invoice if p not in known)
    if not theirs:
        return {"status": "none", "note": "None of these policies were billed last year", "missing": [], "new": new}
    parts = []
    if missing:
        parts.append(f"{len(missing)} {'policy' if len(missing) == 1 else 'policies'} from last year not on this invoice")
    if new:
        parts.append(f"{len(new)} new {'policy' if len(new) == 1 else 'policies'}")
    return {"status": "warn" if missing or new else "ok",
            "note": "; ".join(parts) or "The same policies as last year", "missing": missing, "new": new}


# ---- duplicates ----
def check_duplicate(others: list[dict[str, Any]]) -> dict[str, Any]:
    """others: other runs of the same PDF or the same insurer and invoice number."""
    if not others:
        return {"status": "ok", "note": "No other run of this invoice", "runs": []}
    first = others[0]
    card = f" (#{first['task_short_id']})" if first.get("task_short_id") else ""
    return {"status": "bad", "runs": others,
            "note": f"Possible duplicate of {first['title']}{card}: {first['reason']}"
                    + (f", and {len(others) - 1} more" if len(others) > 1 else "")}


# ---- payment account ----
def account_digits(account: str | None) -> str:
    return re.sub(r"\D", "", account or "")


def check_payment(values: dict[str, Any], insurer: str | None, accounts: list[dict[str, Any]]) -> dict[str, Any]:
    account = values.get("payment_account")
    if not insurer:
        return {"status": "none", "note": "The insurer is not known", "account": account, "known": []}
    known = [a["account"] for a in accounts if a["insurer"] == insurer]
    if not known:
        return {"status": "none", "note": f"No known payment account for {insurer}", "account": account, "known": []}
    if not account:
        return {"status": "warn", "note": "The invoice's payment account could not be read", "account": None,
                "known": known}
    digits = account_digits(account)
    ok = any(d and (d == digits or d in digits or digits in d) for d in map(account_digits, known))
    return {"status": "ok" if ok else "bad", "account": account, "known": known,
            "note": f"Payment account is {insurer}'s known account" if ok else
                    f"Payment account differs from {insurer}'s known account: possible invoice fraud, "
                    "verify with the insurer by phone before paying"}


# ---- due date ----
def check_due(values: dict[str, Any], stored: bool, today: date, rules: RulesDefaults) -> dict[str, Any]:
    raw = values.get("due_date")
    try:
        due = date.fromisoformat(str(raw)) if raw else None
    except ValueError:
        due = None
    if due is None:
        return {"status": "none", "note": "No payment date", "due_date": None, "days": None}
    days = (due - today).days
    base = {"due_date": due.isoformat(), "days": days}
    if stored:
        return {**base, "status": "ok", "note": f"Stored; due {due.isoformat()}"}
    if days < 0:
        return {**base, "status": "bad", "note": f"Overdue since {due.isoformat()} ({-days} days) and not stored"}
    if days <= rules.due_warning_days:
        when = "today" if days == 0 else "tomorrow" if days == 1 else f"in {days} days"
        return {**base, "status": "warn", "note": f"Due {when} ({due.isoformat()}) and not stored"}
    return {**base, "status": "ok", "note": f"Due {due.isoformat()} (in {days} days)"}


def card_notes(checks: dict[str, Any]) -> list[str]:
    """What the card's line says about the checks that need a person (the due date is added
    separately, as it changes every day)."""
    order = ("duplicate", "payment", "policy", "tax", "commission", "policies")
    return [checks[k]["note"] for k in order if k in checks and checks[k]["status"] in ("bad", "warn")]


def with_notes(summary: str, notes: list[str]) -> str:
    """The card's line with the checks' notes; any note means a person must check it."""
    if not notes:
        return summary
    base = summary.removesuffix(" Ready to approve.").removesuffix(" Needs a manual check.")
    return f"{base} {'. '.join(n.rstrip('.') for n in notes)}. Needs a manual check."


def with_due(summary: str, due: dict[str, Any] | None) -> str:
    """The card's line with a warning in front when the invoice is overdue or due soon."""
    if not due or due.get("status") not in ("bad", "warn"):
        return summary
    return f"⚠ {due['note'].removesuffix(' and not stored')}. {summary}"
