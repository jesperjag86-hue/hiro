"""The check "Payment account" on the run page (key "payment"): the invoice's payment account against the insurer's known accounts.

Status: ok (green), bad (red: a person must look), warn (amber), none (not checked: the note
says why). Run for every read by invoices/review.py (Review.checks); shown by
frontend/src/components/Checks.tsx.
"""

from __future__ import annotations

import re
from typing import Any

KEY = "payment"
LABEL = "Payment account"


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
