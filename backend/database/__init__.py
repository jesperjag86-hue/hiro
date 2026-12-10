"""HIRO's database: every table and query, in one place.

    connection.py   connecting (DATABASE_URL), time helpers
    tables.py       the table definitions: what is stored
    upgrade.py      to the latest revision: python -m database upgrade
    alembic/        the revisions: every change to the tables, in order (versions/)
    legacy.py       databases from before Alembic, once
    documents.py    the documents' bytes: in the document store (DOCUMENTS_URL) or here
    views.py        the view run_results (one row per read)
    runs.py         queries: runs, reads, documents
    premiums.py     queries: the premium index
    rules.py        queries: the rules of the checks
    review.py       queries: what employees add before storing
    outbox.py       queries: the outbox

RunStore puts the query files together, so the rest of the app uses one object.

About the tables (from the time they were one file):
HIRO's database: every PDF, every run and every read of it, in one place.

PostgreSQL in Docker and on Azure (Azure Database for PostgreSQL), SQLite for
tests and local development; the same code for both (SQLAlchemy Core).

    documents  one row per distinct PDF (its SHA-256), with the PDF itself, or where
               it is in the document store (location); removed_at once retention removed it
    runs       one row per PDF received from the mailbox; its id is also the task id
               on Horizon's board, so the card's link (/runs/<id>) finds it here, and
               task_short_id is the number on the card (#by6f; Horizon: /t/by6f).
               Status: STAGED (waiting) -> RUNNING -> READY -> STORED
    reads      one row per time a run's PDF was read (Read again adds one): when,
               with which settings (hyperparams.py), the pipeline's whole answer,
               the one line for the board, or why it failed. Nothing is overwritten.
    outbox     the updates for Horizon, sent in order (integrations/horizon.py)
    insurers   the premium index: per insurer and year, how much a premium may rise to the
               next year (lowest and highest increase in percent), and its names on invoices
    last_year_premiums  per insurer, policy and year: the premium before tax, to check a
               premium invoice against the index (invoices/premiums.py); storing a premium
               invoice adds its premiums for the next year's check
    premium_changes  every change to insurers or last_year_premiums: what, old and new
               value, who and when (the /premiums page, or a stored invoice)
    corrections  values an employee corrected before storing (invoices/corrections.py): per
               run and read, the field, the value read and the value corrected, who, when
    customer_letters  letters to the policyholder about premiums outside the index
               (invoices/letters.py), as sent, with who sent them and when
    tax_rules, commission_rates, payment_accounts  the rules of the invoice checks
               (invoices/checks/): tax rate per country and cover, the broker's commission
               per insurer and cover, the insurers' known payment accounts
    alembic_version  the revision this database is at (upgrade.py)
    run_results  a view: one row per finished read, with the invoice's values as
               columns (dates, currency, net, VAT, total) - for queries and exports
"""

from __future__ import annotations

from typing import Any

from .connection import engine_for, iso, iso_ms, now
from .documents import DocumentQueries
from .premiums import PremiumQueries
from .rules import RulesQueries
from .review import ReviewQueries
from .outbox import OutboxQueries
from .runs import Read, Run, RunQueries, new_run_id
from .tables import Schema, schema
from .upgrade import current, head, is_latest, upgrade
from .views import results_view

__all__ = [
    "Read", "Run", "RunStore", "Schema", "current", "engine_for", "head", "is_latest", "iso", "iso_ms", "new_run_id", "now",
    "results_view", "schema", "upgrade",
]


class RunStore(RunQueries, DocumentQueries, PremiumQueries, RulesQueries, ReviewQueries, OutboxQueries):
    """HIRO's database: one object for every query (each file here adds its part)."""

    def __init__(self, database_url: str, *, documents: Any = None, migrate: bool = True):
        """documents: where the documents' bytes go (integrations/documents.py); None: in the
        database. migrate: bring the database to the latest revision first (tests, local
        development); False: refuse to start on an older database (Docker and Azure, where
        the migrate step runs first: python -m database upgrade)."""
        self.engine = engine_for(database_url)
        self.t = schema()
        self.documents = documents
        self.migrated: dict[str, list] = {"legacy": [], "revisions": []}
        if not is_latest(self.engine):
            if not migrate:
                raise RuntimeError("The database is not at the latest revision: run `python -m database upgrade` first")
            self.migrated = upgrade(self.engine)
