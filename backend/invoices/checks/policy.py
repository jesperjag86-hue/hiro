"""The check "Policy in HIPPO" on the run page (key "policy"): each line against the policy HIPPO stored: premium, period, currency.

Status: ok (green), bad (red: a person must look), warn (amber), none (not checked: the note
says why). Run for every read by invoices/review.py (Review.checks); shown by
frontend/src/components/Checks.tsx.
"""

from __future__ import annotations

from typing import Any

from .rules import RulesDefaults, _lines, _num

KEY = "policy"
LABEL = "Policy in HIPPO"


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
