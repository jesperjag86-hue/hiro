"""Alembic's environment: runs the revisions in versions/ on the connection database/upgrade.py
hands it (python -m database upgrade). Never run alembic's own command line: upgrade.py also
brings databases from before Alembic up to the baseline and rebuilds the run_results view."""

from alembic import context

from database.tables import schema

connection = context.config.attributes["connection"]
context.configure(
    connection=connection,
    target_metadata=schema().metadata,
    render_as_batch=connection.dialect.name == "sqlite",  # SQLite changes a column by copying its table
    compare_type=True,
)
with context.begin_transaction():
    context.run_migrations()
