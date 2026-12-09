"""What every check uses: the rules (RulesDefaults: what a new database starts with; the real
figures are edited on the /rules page and kept in HIRO's database) and small helpers."""

from __future__ import annotations

from dataclasses import dataclass, field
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
