"""Brings a database to the latest revision (Alembic, the revisions in alembic/versions/).

    python -m database upgrade     the migrate step before the service starts (<app>-migrate
                                   in Docker, a Container Apps Job on Azure); also moves the
                                   documents out of the database when DOCUMENTS_URL is set

The steps, in one go and safe to repeat:
  1. A database from before Alembic (it has the runs table but no alembic_version) gets its
     old steps (legacy.py) and is marked as at the baseline revision 0001.
  2. Every revision after the one the database is at, in order.
  3. The run_results view is rebuilt (views.py): it is not data, and changes with the tables.

A new table or column: change tables.py, then add a revision in alembic/versions/ (copy the
newest one, next number, down_revision = the one before). Only add in one release (a column
nullable, or with a default); remove a column one release after the code stopped using it.
Never edit a revision that has run anywhere.
"""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text
from sqlalchemy.engine import Connection, Engine

from . import legacy
from .tables import schema
from .views import results_view

BASELINE = "0001"


def config(connection: Connection | None = None) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(Path(__file__).parent / "alembic"))
    cfg.attributes["connection"] = connection
    return cfg


def head() -> str:
    return ScriptDirectory.from_config(config()).get_current_head()  # type: ignore[return-value]


def current(engine: Engine) -> str | None:
    with engine.connect() as c:
        return MigrationContext.configure(c).get_current_revision()


def is_latest(engine: Engine) -> bool:
    return current(engine) == head()


def upgrade(engine: Engine) -> dict[str, list]:
    """Returns what ran: the old steps (legacy) and the revisions."""
    ran: dict[str, list] = {"legacy": [], "revisions": []}
    names = set(inspect(engine).get_table_names())
    if "runs" in names and "alembic_version" not in names:
        ran["legacy"] = legacy.bring_up(engine, schema().metadata)
        with engine.begin() as c:
            command.stamp(config(c), BASELINE)
    before = current(engine)
    with engine.begin() as c:
        c.execute(text("DROP VIEW IF EXISTS run_results"))  # depends on the tables; rebuilt below
        command.upgrade(config(c), "head")
        for statement in results_view(c.dialect.name):
            c.execute(text(statement))
    script = ScriptDirectory.from_config(config())
    ran["revisions"] = [r.revision for r in reversed(list(script.iterate_revisions(head(), before)))]
    return ran
