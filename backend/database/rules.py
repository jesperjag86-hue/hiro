"""The rules of the checks: tax rules, commission rates, payment accounts."""

from __future__ import annotations

from typing import Any

from sqlalchemy import delete, insert, select, Table, update
from sqlalchemy.engine import Engine

from .connection import iso, now
from .tables import Schema


class RulesQueries:
    """The rules of the checks: tax rules, commission rates, payment accounts."""

    engine: Engine
    t: Schema

    # ---- the rules of the checks (invoices/checks/) ----
    def add_rules(self, defaults: Any) -> None:
        """Adds the default rules that are not there yet; never changes one that is."""
        t = self.t
        with self.engine.begin() as c:
            have = {(r[0], r[1]) for r in c.execute(select(t.tax_rules.c.country, t.tax_rules.c.cover))}
            for rule in defaults.tax_rules:
                if (rule.country, rule.cover) not in have:
                    c.execute(insert(t.tax_rules).values(country=rule.country, cover=rule.cover, rate_pct=rule.rate_pct,
                                                         note=rule.note or None, updated_at=now()))
            have = {(r[0], r[1]) for r in c.execute(select(t.commission_rates.c.insurer, t.commission_rates.c.cover))}
            for rate in defaults.commission_rates:
                if (rate.insurer, rate.cover) not in have:
                    c.execute(insert(t.commission_rates).values(insurer=rate.insurer, cover=rate.cover,
                                                                rate_pct=rate.rate_pct, updated_at=now()))
            have = {(r[0], r[1]) for r in c.execute(select(t.payment_accounts.c.insurer, t.payment_accounts.c.account))}
            for account in defaults.payment_accounts:
                if (account.insurer, account.account) not in have:
                    c.execute(insert(t.payment_accounts).values(insurer=account.insurer, account=account.account,
                                                                note=account.note or None, updated_at=now()))

    def _rows(self, table: Table, *order: Any) -> list[dict[str, Any]]:
        with self.engine.connect() as c:
            rows = c.execute(select(table).order_by(*order)).mappings().all()
        return [{k: (iso(v) if k == "updated_at" else v) for k, v in r.items() if k != "n"} for r in rows]

    def tax_rules(self) -> list[dict[str, Any]]:
        return self._rows(self.t.tax_rules, self.t.tax_rules.c.country, self.t.tax_rules.c.cover)

    def commission_rates(self) -> list[dict[str, Any]]:
        return self._rows(self.t.commission_rates, self.t.commission_rates.c.insurer, self.t.commission_rates.c.cover)

    def payment_accounts(self) -> list[dict[str, Any]]:
        return self._rows(self.t.payment_accounts, self.t.payment_accounts.c.insurer)

    def set_tax_rule(self, country: str, cover: str, rate_pct: float | None, by: str | None) -> None:
        t = self.t.tax_rules
        with self.engine.begin() as c:
            row = c.execute(select(t).where(t.c.country == country, t.c.cover == cover)).mappings().first()
            item = f"{country} {cover}"
            if row is None:
                c.execute(insert(t).values(country=country, cover=cover, rate_pct=rate_pct, updated_at=now()))
                self._log(c, "tax_rules", item, "added", None, rate_pct, by, "page")
            elif row["rate_pct"] != rate_pct:
                c.execute(update(t).where(t.c.n == row["n"]).values(rate_pct=rate_pct, updated_at=now()))
                self._log(c, "tax_rules", item, "rate_pct", row["rate_pct"], rate_pct, by, "page")

    def set_commission_rate(self, insurer: str, cover: str, rate_pct: float, by: str | None) -> None:
        t = self.t.commission_rates
        with self.engine.begin() as c:
            row = c.execute(select(t).where(t.c.insurer == insurer, t.c.cover == cover)).mappings().first()
            item = f"{insurer} {cover}"
            if row is None:
                c.execute(insert(t).values(insurer=insurer, cover=cover, rate_pct=rate_pct, updated_at=now()))
                self._log(c, "commission_rates", item, "added", None, rate_pct, by, "page")
            elif row["rate_pct"] != rate_pct:
                c.execute(update(t).where(t.c.n == row["n"]).values(rate_pct=rate_pct, updated_at=now()))
                self._log(c, "commission_rates", item, "rate_pct", row["rate_pct"], rate_pct, by, "page")

    def add_payment_account(self, insurer: str, account: str, by: str | None) -> bool:
        t = self.t.payment_accounts
        with self.engine.begin() as c:
            if c.execute(select(t.c.n).where(t.c.insurer == insurer, t.c.account == account)).first():
                return False
            c.execute(insert(t).values(insurer=insurer, account=account, updated_at=now()))
            self._log(c, "payment_accounts", insurer, "added", None, account, by, "page")
            return True

    def delete_payment_account(self, insurer: str, account: str, by: str | None) -> bool:
        t = self.t.payment_accounts
        with self.engine.begin() as c:
            gone = c.execute(delete(t).where(t.c.insurer == insurer, t.c.account == account)).rowcount > 0
            if gone:
                self._log(c, "payment_accounts", insurer, "deleted", account, None, by, "page")
            return gone
