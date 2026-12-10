"""Databases from before Alembic (December 2026): the old way of changing them, run once by
upgrade.py on such a database before it is marked as at the baseline revision 0001.

Nothing new goes here: a change to the tables is a revision in alembic/versions/. Remove this
file once every database has an alembic_version table."""

from __future__ import annotations

from sqlalchemy import inspect, JSON, MetaData, text
from sqlalchemy.engine import Engine


def migrations(dialect: str) -> list[list[str]]:
    """Changes to existing tables, in order; migration n brings a database to version n.
    Runs once per database (schema_version). A new database starts at the latest
    version. Append new steps; never edit one that has run."""
    if dialect == "postgresql":
        to_json = "ALTER TABLE {0} ALTER COLUMN result TYPE jsonb USING CASE WHEN result IS NULL THEN NULL ELSE jsonb_build_object('summary', result) END"
    else:  # SQLite keeps the column's declared type; the values become JSON
        to_json = "UPDATE {0} SET result = json_object('summary', result) WHERE result IS NOT NULL AND NOT json_valid(result)"
    return [
        # 1: result from a line of text to JSON: {"summary": the line} (newer reads add outcome, values, ...)
        [to_json.format("runs"), to_json.format("reads")],
    ]


def migrate(engine: Engine, new_database: bool) -> list[int]:
    """Brings the database to the latest version; returns the migrations that ran."""
    steps = migrations(engine.dialect.name)
    ran = []
    with engine.begin() as c:
        c.execute(text("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)"))
        version = c.execute(text("SELECT MAX(version) FROM schema_version")).scalar()
        if version is None:
            version = len(steps) if new_database else 0
            c.execute(text("INSERT INTO schema_version (version) VALUES (:v)"), {"v": version})
        for number, statements in enumerate(steps, start=1):
            if number > version:
                for statement in statements:
                    c.execute(text(statement))
                c.execute(text("UPDATE schema_version SET version = :v"), {"v": number})
                ran.append(number)
    return ran


def add_missing_columns(engine: Engine, md: MetaData) -> list[str]:
    """Adds columns that exist in the code but not yet in the database (a newer version
    of HIRO on an older database). Only new, nullable columns: nothing is changed or
    dropped. Returns what was added, as table.column."""
    existing = inspect(engine)
    added = []
    with engine.begin() as c:
        for table in md.sorted_tables:
            have = {col["name"] for col in existing.get_columns(table.name)}
            for col in table.columns:
                if col.name not in have and col.nullable:
                    kind = col.type.compile(dialect=engine.dialect)
                    c.execute(text(f'ALTER TABLE {table.name} ADD COLUMN {col.name} {kind}'))
                    if col.index:
                        c.execute(text(f"CREATE INDEX IF NOT EXISTS ix_{table.name}_{col.name} ON {table.name} ({col.name})"))
                    added.append(f"{table.name}.{col.name}")
    return added


def bring_up(engine: Engine, md: MetaData) -> list[int]:
    """A database from before Alembic, to the shape of the baseline revision: missing tables
    and nullable columns are added, then the old numbered steps run. Returns the steps that ran."""
    with engine.begin() as c:
        c.execute(text("DROP VIEW IF EXISTS run_results"))  # depends on the tables; upgrade.py rebuilds it
    md.create_all(engine)  # missing tables; never drops anything
    add_missing_columns(engine, md)
    return migrate(engine, new_database=False)
