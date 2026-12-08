"""What an employee does with a read invoice before and when storing it:

- correct values the pipeline misread (runs/corrections.py): the run page then shows the
  corrected values, the premium index check on them, and Horizon's card the new line;
- read and send the letter to the policyholder when premiums rose outside the index
  (runs/letters.py);
- store it: the premiums on a stored premium invoice become "last year's premium" for the
  next year's check (table last_year_premiums), so the index fills itself.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from .corrections import CorrectionError, CorrectionRules, apply_corrections, field_kind, parse_value, split_field
from .letters import LetterTemplates, draft_letter
from .premiums import PremiumIndexDefaults, find_insurer, with_premium_note
from .reading import result_line
from .store import Run, RunStore


@dataclass(frozen=True)
class Review:
    store: RunStore
    index: PremiumIndexDefaults = field(default_factory=PremiumIndexDefaults)
    rules: CorrectionRules = field(default_factory=CorrectionRules)
    letters: LetterTemplates = field(default_factory=LetterTemplates)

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
            values, read_values = apply_corrections(values, corrections, self.rules)
            check = self.store.premium_check(values, self.index)
        return values, check, corrections, read_values

    def summary(self, values: dict[str, Any], check: dict[str, Any] | None) -> str:
        """The card's line for corrected values."""
        line, _ = result_line({"status": "ok", "problems": [], "invoice": {"values": values}})
        if values.get("adds_up") is False:
            line = line.removesuffix(" Ready to approve.") + " The lines do not add up. Needs a manual check."
        return with_premium_note(line, check)

    def view(self, run: Run, signed_by: str | None = None) -> dict[str, Any]:
        """The run as the page shows it: as read, plus corrections, the corrected values and
        check, the letter's draft and the letters sent."""
        data = run.to_json()
        values, check, corrections, read_values = self.effective(run)
        data["corrections"] = corrections
        data["corrected"] = {
            "values": values, "premium_check": check, "read_values": read_values, "summary": self.summary(values, check),
        } if corrections else None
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
            value = parse_value(name, change.get("value"), self.rules)
            key, line = split_field(name, self.rules)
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
        values, check, _, _ = self.effective(self.store.get(run.id) or run)
        return self.summary(values, check)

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


__all__ = ["CorrectionError", "Review"]
