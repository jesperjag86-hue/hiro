"""The checks of a read invoice: one file per check, named after it.

    On the run page              key         file (backend/invoices/checks/)  function
    Duplicate                    duplicate   duplicate.py                  check_duplicate
    Payment account              payment     payment.py                    check_payment
    Policy in HIPPO              policy      policy.py                     check_policy
    Tax                          tax         tax.py                        check_tax
    Commission                   commission  commission.py                 check_commission
    Policies since last year     policies    policies.py                   check_policies
    Payment date                 due         due.py                        check_due

Two more checks are made elsewhere: the lines add up (the pipeline's check step,
backend/pipeline/nodes/check.py) and the premium index (backend/invoices/premiums.py).

rules.py has what they share: the rules (RulesDefaults; the real figures are edited on the
/rules page) and helpers. card.py puts their notes on the card's line in Horizon.
invoices/review.py (Review.checks) runs them for every read; frontend/src/components/Checks.tsx
shows them, with the label and the file below, as CHECKS says.

Each check is {"status": ok | bad | warn | none, "note": one line, ...details}; "bad" and
"warn" need a person, "none" means it could not be checked (the note says why).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from . import commission, due, duplicate, payment, policies, policy, tax
from .card import card_notes, with_due, with_notes
from .commission import check_commission, commission_rate
from .due import check_due
from .duplicate import check_duplicate
from .payment import account_digits, check_payment
from .policies import check_policies
from .policy import check_policy
from .rules import CommissionRate, PaymentAccount, RulesDefaults, TaxRule, country_of, status_of
from .tax import check_tax


@dataclass(frozen=True)
class CheckInfo:
    key: str  # the check's key in the result ("policy")
    label: str  # its name on the run page ("Policy in HIPPO")
    source: str  # where it is calculated ("backend/invoices/checks/policy.py · check_policy")


def info(module: Any, function: Any) -> CheckInfo:
    return CheckInfo(module.KEY, module.LABEL,
                     f"backend/invoices/checks/{module.__name__.rsplit('.', 1)[-1]}.py · {function.__name__}")


# In the order the page shows them.
CHECKS: tuple[CheckInfo, ...] = (
    info(duplicate, check_duplicate),
    info(payment, check_payment),
    info(policy, check_policy),
    info(tax, check_tax),
    info(commission, check_commission),
    info(policies, check_policies),
    info(due, check_due),
)


def labelled(checks: dict[str, Any]) -> dict[str, Any]:
    """Each check with its label and the file and function that calculated it, for the page."""
    by_key = {c.key: c for c in CHECKS}
    return {k: ({**v, "label": by_key[k].label, "source": by_key[k].source} if k in by_key and isinstance(v, dict) else v)
            for k, v in checks.items()}


__all__ = [
    "CHECKS", "CheckInfo", "CommissionRate", "PaymentAccount", "RulesDefaults", "TaxRule", "account_digits",
    "card_notes", "check_commission", "check_due", "check_duplicate", "check_payment", "check_policies",
    "check_policy", "check_tax", "commission_rate", "country_of", "labelled", "status_of", "with_due", "with_notes",
]
