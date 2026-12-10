"""What HIRO and the employee do with a read invoice, before and when storing it:

- the checks (invoices/checks/, one file per check): tax, commission, the policy in HIPPO, policies missing since
  last year, duplicates, the payment account, the due date; with the premium index
  (invoices/premiums.py) they decide the card's line on Horizon's board;
- corrections of values the pipeline misread (invoices/corrections.py): the page, the checks
  and the card then use the corrected values;
- the letter to the policyholder when premiums rose outside the index (invoices/letters.py);
- storing: a premium invoice's premiums become next year's "last year's premium", and
  the booking file for the finance system (CSV) can be downloaded.
"""

from __future__ import annotations

import csv
import io
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Callable

from invoices.checks import (
    RulesDefaults,
    card_notes,
    check_commission,
    check_due,
    check_duplicate,
    check_payment,
    check_policies,
    check_policy,
    check_tax,
    commission_rate,
    country_of,
    labelled,
    status_of,
    with_due,
    with_notes,
)
from invoices.corrections import CorrectionError, CorrectionRules, apply_corrections, field_kind, parse_value, split_field
from integrations.hippo import Lookup
from invoices.letters import LetterTemplates, draft_letter
from invoices.premiums import PremiumIndexDefaults, find_insurer, with_premium_note
from integrations.pipeline import result_line
from database import Run, RunStore

DUE_PREFIX = re.compile(r"^⚠ [^.]*\. ")


@dataclass(frozen=True)
class Review:
    store: RunStore
    index: PremiumIndexDefaults = field(default_factory=PremiumIndexDefaults)
    rules: RulesDefaults = field(default_factory=RulesDefaults)
    corrections_rules: CorrectionRules = field(default_factory=CorrectionRules)
    letters: LetterTemplates = field(default_factory=LetterTemplates)
    hippo: Lookup | None = None  # None: HIPPO is not connected
    today: Callable[[], date] = date.today

    # ---- the checks ----
    def hippo_records(self, values: dict[str, Any], cache: dict[str, Any] | None) -> dict[str, Any] | None:
        """HIPPO's records for every policy on the invoice: from the cache (kept with the read),
        and looked up for the policies not in it. None when HIPPO is not connected."""
        if self.hippo is None:
            return None
        records = dict(cache or {})
        for line in values.get("lines") or []:
            number = str(line.get("policy_number") or "") if isinstance(line, dict) else ""
            if number and line.get("cover") not in self.rules.not_policies and records.get(number) is None:
                records[number] = self.hippo(number)
        return records

    def checks(self, run: Run, values: dict[str, Any], hippo: dict[str, Any] | None,
               stored: bool = False) -> dict[str, Any]:
        insurer = find_insurer(values.get("issuer"), self.store.insurers(self.index.index_year))
        name = insurer["name"] if insurer else None
        last_year = self.store.last_year_premiums(self.index.index_year, name) if name else []
        others = self.store.other_runs_of(run.id, run.pdf_sha256, name, values.get("invoice_number"))
        checks = {
            "duplicate": check_duplicate(others),
            "payment": check_payment(values, name, self.store.payment_accounts()),
            "policy": check_policy(values, hippo, self.rules),
            "tax": check_tax(values, country_of(values, insurer, self.rules), self.store.tax_rules(), self.rules),
            "commission": check_commission(values, name, self.store.commission_rates(), self.rules),
            "policies": check_policies(values, name, last_year, self.rules),
            "due": check_due(values, stored, self.today(), self.rules),
        }
        checks["status"] = status_of([c["status"] for k, c in checks.items() if k != "due"])
        return labelled(checks)  # each with its label and the file that calculated it (invoices/checks/)

    def card_line(self, summary: str, checks: dict[str, Any]) -> str:
        """The read's line, with what the checks found and a due date warning in front."""
        return with_due(with_notes(DUE_PREFIX.sub("", summary), card_notes(checks)), checks.get("due"))

    def after_read(self, run: Run, result: dict[str, Any]) -> dict[str, Any]:
        """A finished read: its premium index check and checks, and the card's line (worker)."""
        values = result["values"]
        premium = self.store.premium_check(values, self.index)
        summary = result["summary"]
        if premium is not None:
            summary = with_premium_note(summary, premium)
            result["premium_check"] = premium
        hippo = self.hippo_records(values, None)
        checks = self.checks(run, values, hippo)
        result.update(summary=self.card_line(summary, checks), checks=checks)
        if hippo is not None:
            result["hippo_records"] = hippo
        due = checks["due"]
        if due["status"] in ("bad", "warn"):
            self.store.set_due_warned(run.id, f"{due['status']}:{self.today().isoformat()}")
        return result

    # ---- the values as the employee sees them ----
    def _latest_read(self, run: Run) -> int | None:
        return run.finished[-1].number if run.finished else None

    def effective(self, run: Run) -> tuple[dict[str, Any], dict[str, Any] | None, list[dict[str, Any]], dict[str, Any]]:
        """(values, premium check, corrections of the latest read, field -> value read)."""
        values = (run.result or {}).get("values") or {}
        check = (run.result or {}).get("premium_check")
        number = self._latest_read(run)
        corrections = self.store.corrections(run.id, number) if number is not None else []
        read_values: dict[str, Any] = {}
        if corrections:
            values, read_values = apply_corrections(values, corrections, self.corrections_rules)
            check = self.store.premium_check(values, self.index)
        return values, check, corrections, read_values

    def summary(self, values: dict[str, Any], check: dict[str, Any] | None) -> str:
        """The read part of the card's line for corrected values."""
        line, _ = result_line({"status": "ok", "problems": [], "invoice": {"values": values}})
        if values.get("adds_up") is False:
            line = line.removesuffix(" Ready to approve.") + " The lines do not add up. Needs a manual check."
        return with_premium_note(line, check)

    def current(self, run: Run) -> dict[str, Any]:
        """Everything about the run now: values (corrected), premium check, checks, card line."""
        values, premium, corrections, read_values = self.effective(run)
        hippo = self.hippo_records(values, (run.result or {}).get("hippo_records"))
        checks = self.checks(run, values, hippo, stored=run.status == "STORED")
        base = self.summary(values, premium) if corrections else DUE_PREFIX.sub("", (run.result or {}).get("summary") or "")
        line = self.card_line(base, checks) if run.result and not run.error else (run.result or {}).get("summary", "")
        return {"values": values, "premium_check": premium, "corrections": corrections, "read_values": read_values,
                "checks": checks, "summary": line}

    def view(self, run: Run, signed_by: str | None = None) -> dict[str, Any]:
        """The run as the page shows it: as read, plus corrections, the checks now, the
        letter's draft and the letters sent."""
        data = run.to_json()
        now = self.current(run) if run.result and not run.error else None
        data["corrections"] = now["corrections"] if now else []
        data["corrected"] = {
            "values": now["values"], "premium_check": now["premium_check"], "read_values": now["read_values"],
            "summary": now["summary"],
        } if now and now["corrections"] else None
        data["checks"] = now["checks"] if now else None
        data["card_line"] = now["summary"] if now else None
        values, check = (now["values"], now["premium_check"]) if now else ({}, None)
        insurer = find_insurer(values.get("issuer"), self.store.insurers(self.index.index_year)) if check else None
        data["letter_draft"] = draft_letter(values, check, insurer["country"] if insurer else None, self.letters,
                                            signed_by)
        data["letters"] = self.store.letters(run.id)
        return data

    # ---- corrections ----
    def correct(self, run: Run, changes: list[dict[str, Any]], by: str | None) -> str:
        """Saves the corrections (field, value) that change something; returns the card's new
        line. Raises CorrectionError (shown to the employee)."""
        if run.status != "READY" or run.error:
            raise CorrectionError("Only a result that is ready to store can be corrected")
        number = self._latest_read(run)
        read = (run.result or {}).get("values") or {}
        current, _, _, _ = self.effective(run)
        rows = []
        for change in changes:
            name = str(change.get("field") or "")
            value = parse_value(name, change.get("value"), self.corrections_rules)
            key, line = split_field(name, self.corrections_rules)
            if line is None:
                was, now = read.get(key), current.get(key)
            else:
                lines = read.get("lines") if isinstance(read.get("lines"), list) else []
                if line >= len(lines):
                    raise CorrectionError(f"{name}: the invoice has no line {line + 1}")
                was, now = lines[line].get(key), current["lines"][line].get(key)
            if value != now:
                rows.append({"field": name, "read_value": was, "new_value": value})
        if rows:
            self.store.add_corrections(run.id, number, rows, by)
        return self.current(self.store.get(run.id) or run)["summary"]

    def accuracy(self) -> dict[str, Any]:
        """Per field: of the stored runs, how many needed a correction."""
        counts = self.store.correction_counts()
        runs_per_field: dict[str, set[str]] = defaultdict(set)
        for run_id, name in counts["corrected"]:
            runs_per_field[field_kind(name)].add(run_id)
        stored = counts["stored_runs"]
        fields = [{"field": name, "corrected_runs": len(ids),
                   "right_pct": round(100 * (1 - len(ids) / stored), 1) if stored else None}
                  for name, ids in sorted(runs_per_field.items(), key=lambda x: -len(x[1]))]
        return {"stored_runs": stored, "corrected_runs": len({r for r, _ in counts["corrected"]}), "fields": fields}

    # ---- due date warnings on Horizon's card (worker, every few minutes) ----
    def due_warnings(self) -> list[tuple[Run, str]]:
        """Runs not stored that became due soon or overdue since their card last said so:
        (run, the card's new line). Marks them as warned for today."""
        out = []
        today = self.today().isoformat()
        for run in self.store.ready_runs():
            if run.error or not run.result:
                continue
            values, _, _, _ = self.effective(run)
            due = check_due(values, False, self.today(), self.rules)
            key = f"{due['status']}:{today}"
            if due["status"] in ("bad", "warn") and self.store.due_warned(run.id) != key:
                out.append((run, self.current(run)["summary"]))
                self.store.set_due_warned(run.id, key)
        return out

    # ---- storing ----
    def next_year_premiums(self, run: Run) -> list[dict[str, Any]]:
        """The premiums on a premium invoice, as rows for last_year_premiums: per policy and
        the year it covers (its period's start, else the year after the index year)."""
        values, check, _, _ = self.effective(run)
        if not check or not check.get("insurer"):
            return []
        totals: dict[tuple[str, int], float] = defaultdict(float)
        details: dict[tuple[str, int], str | None] = {}
        for line in values.get("lines") or []:
            premium = line.get("premium")
            if (not line.get("policy_number") or line.get("cover") in self.index.not_checked
                    or not isinstance(premium, (int, float))):
                continue
            start = str(line.get("period_start") or "")
            year = int(start[:4]) if re.match(r"\d{4}-", start) else self.index.index_year + 1
            key = (str(line["policy_number"]), year)
            totals[key] += premium
            what = ": ".join(x for x in (line.get("description"), line.get("insured_object")) if x)
            details.setdefault(key, what or None)
        return [{"insurer": check["insurer"], "policy_number": policy, "year": year, "premium": round(total, 2),
                 "currency": values.get("currency"), "policyholder": values.get("customer"),
                 "description": details[(policy, year)]}
                for (policy, year), total in totals.items()]

    def store_run(self, run: Run, by: str | None) -> int | None:
        """Stores the run; a premium invoice's premiums become next year's "last year". Returns
        how many premiums were added or changed, or None when the run was not ready."""
        rows = self.next_year_premiums(run)
        if not self.store.store(run.id, by):
            return None
        changed = 0
        for row in rows:
            changed += self.store.set_premium(row, by, source=f"run {run.id}", source_run_id=run.id) != "same"
        return changed

    # ---- the booking file for the finance system ----
    BOOKING_COLUMNS = (
        "run_id", "card", "stored_at", "stored_by", "insurer", "issuer", "policyholder", "invoice_number",
        "invoice_date", "due_date", "currency", "payment_account", "payment_reference", "line", "cover",
        "policy_number", "description", "insured_object", "period_start", "period_end", "premium", "tax", "amount",
        "commission_pct", "commission", "to_insurer",
    )

    def booking_rows(self, run: Run) -> list[dict[str, Any]]:
        """One row per line (or one for an invoice without lines): what the policyholder pays
        (amount), the broker's commission, and what goes on to the insurer (amount - commission)."""
        values, _, _, _ = self.effective(run)
        insurer = find_insurer(values.get("issuer"), self.store.insurers(self.index.index_year))
        name = insurer["name"] if insurer else None
        rates = self.store.commission_rates()
        head = {
            "run_id": run.id, "card": run.task_short_id or "", "stored_at": run.stored_at or "",
            "stored_by": run.stored_by or "", "insurer": name or "", "issuer": values.get("issuer") or "",
            "policyholder": values.get("customer") or "", "invoice_number": values.get("invoice_number") or "",
            "invoice_date": values.get("invoice_date") or "", "due_date": values.get("due_date") or "",
            "currency": values.get("currency") or "", "payment_account": values.get("payment_account") or "",
            "payment_reference": values.get("payment_reference") or "",
        }
        lines = [l for l in values.get("lines") or [] if isinstance(l, dict)]
        if not lines:
            total = values.get("total")
            return [{**head, "line": "", "amount": total if total is not None else "", "to_insurer": ""}]
        rows = []
        for i, line in enumerate(lines, start=1):
            premium, amount = line.get("premium"), line.get("amount")
            rate = commission_rate(name, line.get("cover"), rates) if line.get("cover") != "item" else None
            commission = round(premium * rate / 100, 2) if isinstance(premium, (int, float)) and rate is not None else None
            to_insurer = round(amount - commission, 2) if isinstance(amount, (int, float)) and commission is not None else amount
            rows.append({**head, "line": i, **{k: line.get(k) for k in (
                "cover", "policy_number", "description", "insured_object", "period_start", "period_end",
                "premium", "tax", "amount")}, "commission_pct": rate, "commission": commission,
                "to_insurer": to_insurer})
        return rows

    def booking_csv(self, runs: list[Run]) -> str:
        out = io.StringIO()
        writer = csv.DictWriter(out, fieldnames=self.BOOKING_COLUMNS, extrasaction="ignore", delimiter=";")
        writer.writeheader()
        for run in runs:
            for row in self.booking_rows(run):
                writer.writerow({k: ("" if v is None else v) for k, v in row.items()})
        return out.getvalue()


__all__ = ["CorrectionError", "Review"]
