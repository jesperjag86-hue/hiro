"""The premium index: insurers, last year's premiums, and their change log."""

from __future__ import annotations

from dataclasses import field
from typing import Any

from sqlalchemy import delete, insert, select, update
from sqlalchemy.engine import Engine

from .connection import iso, now
from .tables import Schema
from invoices.premiums import check_premiums, find_insurer, PremiumIndexDefaults


class PremiumQueries:
    """The premium index: insurers, last year's premiums, and their change log."""

    engine: Engine
    t: Schema

    # ---- the premium index (invoices/premiums.py) ----
    def add_insurers(self, insurers: Any, index_year: int) -> int:
        """Adds the insurers not yet in the table for index_year; never changes one that is
        there (its range may have been set by hand). Returns how many were added."""
        t = self.t
        with self.engine.begin() as c:
            have = set(c.execute(select(t.insurers.c.name).where(t.insurers.c.index_year == index_year)).scalars())
            new = [i for i in insurers if i.name not in have]
            for i in new:
                c.execute(insert(t.insurers).values(
                    name=i.name, index_year=index_year, country=i.country, increase_min_pct=i.increase_min_pct,
                    increase_max_pct=i.increase_max_pct, aliases=list(i.aliases), updated_at=now()))
        return len(new)

    def insurers(self, index_year: int) -> list[dict[str, Any]]:
        t = self.t
        with self.engine.connect() as c:
            rows = c.execute(select(t.insurers).where(t.insurers.c.index_year == index_year)
                             .order_by(t.insurers.c.country, t.insurers.c.name)).mappings().all()
        return [{"name": r["name"], "index_year": r["index_year"], "country": r["country"],
                 "increase_min_pct": r["increase_min_pct"], "increase_max_pct": r["increase_max_pct"],
                 "aliases": list(r["aliases"] or []), "updated_at": iso(r["updated_at"])} for r in rows]

    def add_last_year_premiums(self, rows: list[dict[str, Any]]) -> int:
        """Adds the premiums not yet known (insurer, policy number, year); never changes one
        that is there. Returns how many were added."""
        t = self.t
        added = 0
        with self.engine.begin() as c:
            for row in rows:
                there = c.execute(select(t.last_year_premiums.c.n).where(
                    t.last_year_premiums.c.insurer == row["insurer"],
                    t.last_year_premiums.c.policy_number == row["policy_number"],
                    t.last_year_premiums.c.year == row["year"])).first()
                if there is None:
                    c.execute(insert(t.last_year_premiums).values(
                        insurer=row["insurer"], policy_number=row["policy_number"], year=row["year"],
                        premium=row["premium"], currency=row.get("currency"), policyholder=row.get("policyholder"),
                        description=row.get("description"), updated_at=now()))
                    added += 1
        return added

    def last_year_premiums(self, year: int, insurer: str | None = None) -> list[dict[str, Any]]:
        t = self.t
        query = select(t.last_year_premiums).where(t.last_year_premiums.c.year == year)
        if insurer is not None:
            query = query.where(t.last_year_premiums.c.insurer == insurer)
        with self.engine.connect() as c:
            rows = c.execute(query.order_by(t.last_year_premiums.c.insurer, t.last_year_premiums.c.policy_number)
                             ).mappings().all()
        return [{"insurer": r["insurer"], "policy_number": r["policy_number"], "year": r["year"],
                 "premium": float(r["premium"]), "currency": r["currency"], "policyholder": r["policyholder"],
                 "description": r["description"], "updated_at": iso(r["updated_at"])} for r in rows]

    def premium_check(self, values: dict[str, Any], defaults: PremiumIndexDefaults) -> dict[str, Any] | None:
        """The premium index check of a read invoice's values (None: not a premium invoice)."""
        insurers = self.insurers(defaults.index_year)
        insurer = find_insurer(values.get("issuer"), insurers)
        known = self.last_year_premiums(defaults.index_year, insurer["name"]) if insurer else []
        last_year = {(r["insurer"], r["policy_number"]): r for r in known}
        return check_premiums(values, insurers, last_year, defaults)

    # ---- editing the premium index (the /premiums page, and stored invoices) ----
    def _log(self, c: Any, table: str, item: str, field: str, old: Any, new: Any, by: str | None, source: str) -> None:
        c.execute(insert(self.t.premium_changes).values(
            table_name=table, item=item, field=field, old_value=old, new_value=new, changed_by=by, source=source,
            changed_at=now()))

    def set_insurer(self, name: str, index_year: int, changes: dict[str, Any], by: str | None,
                    source: str = "page") -> bool:
        """Changes an insurer's range, country or aliases, or adds the insurer; every change is
        logged. Returns True when something changed."""
        t = self.t
        fields = ("country", "increase_min_pct", "increase_max_pct", "aliases")
        with self.engine.begin() as c:
            row = c.execute(select(t.insurers).where(t.insurers.c.name == name, t.insurers.c.index_year == index_year)
                            ).mappings().first()
            item = f"{name} {index_year}"
            if row is None:
                values = {k: changes.get(k) for k in fields}
                values["aliases"] = list(values["aliases"] or [])
                c.execute(insert(t.insurers).values(name=name, index_year=index_year, updated_at=now(), **values))
                self._log(c, "insurers", item, "added", None, values, by, source)
                return True
            changed = {k: v for k, v in changes.items() if k in fields and v != row[k]}
            if changed:
                c.execute(update(t.insurers).where(t.insurers.c.n == row["n"]).values(updated_at=now(), **changed))
                for k, v in changed.items():
                    self._log(c, "insurers", item, k, row[k], v, by, source)
            return bool(changed)

    def set_premium(self, row: dict[str, Any], by: str | None, source: str = "page",
                    source_run_id: str | None = None) -> str:
        """Adds or changes last year's premium for one policy; logged. Returns added | changed | same."""
        t = self.t
        lp = t.last_year_premiums
        fields = ("premium", "currency", "policyholder", "description")
        item = f"{row['insurer']} {row['policy_number']} {row['year']}"
        with self.engine.begin() as c:
            there = c.execute(select(lp).where(lp.c.insurer == row["insurer"], lp.c.policy_number == row["policy_number"],
                                               lp.c.year == row["year"])).mappings().first()
            if there is None:
                c.execute(insert(lp).values(insurer=row["insurer"], policy_number=row["policy_number"], year=row["year"],
                                            updated_at=now(), source_run_id=source_run_id,
                                            **{k: row.get(k) for k in fields}))
                self._log(c, "last_year_premiums", item, "added", None, {k: row.get(k) for k in fields}, by, source)
                return "added"
            old = {k: (float(there[k]) if k == "premium" else there[k]) for k in fields}
            changed = {k: row[k] for k in fields if row.get(k) is not None and row[k] != old[k]}
            if not changed:
                return "same"
            c.execute(update(lp).where(lp.c.n == there["n"]).values(
                updated_at=now(), source_run_id=source_run_id or there["source_run_id"], **changed))
            for k, v in changed.items():
                self._log(c, "last_year_premiums", item, k, old[k], v, by, source)
            return "changed"

    def delete_premium(self, insurer: str, policy_number: str, year: int, by: str | None) -> bool:
        t = self.t
        lp = t.last_year_premiums
        with self.engine.begin() as c:
            there = c.execute(select(lp).where(lp.c.insurer == insurer, lp.c.policy_number == policy_number,
                                               lp.c.year == year)).mappings().first()
            if there is None:
                return False
            c.execute(delete(lp).where(lp.c.n == there["n"]))
            self._log(c, "last_year_premiums", f"{insurer} {policy_number} {year}", "deleted",
                      {"premium": float(there["premium"]), "currency": there["currency"]}, None, by, "page")
            return True

    def premium_changes(self, limit: int = 50, tables: tuple[str, ...] | None = None) -> list[dict[str, Any]]:
        t = self.t
        query = select(t.premium_changes)
        if tables:
            query = query.where(t.premium_changes.c.table_name.in_(tables))
        with self.engine.connect() as c:
            rows = c.execute(query.order_by(t.premium_changes.c.n.desc()).limit(limit)).mappings().all()
        return [{"table": r["table_name"], "item": r["item"], "field": r["field"], "old_value": r["old_value"],
                 "new_value": r["new_value"], "changed_by": r["changed_by"], "source": r["source"],
                 "changed_at": iso(r["changed_at"])} for r in rows]
