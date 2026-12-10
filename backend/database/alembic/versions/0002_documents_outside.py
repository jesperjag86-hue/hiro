"""The documents' bytes may live outside the database (the document store, DOCUMENTS_URL):
content may be empty, location says where they are; removed_at, once retention removed them.

Revision 0002, after 0001. 2026-12-09

Safe on a database whose columns legacy.py already added (a database from before Alembic).
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    have = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("documents")}
    with op.batch_alter_table("documents") as table:
        table.alter_column("content", existing_type=sa.LargeBinary(), nullable=True)
        if "location" not in have:
            table.add_column(sa.Column("location", sa.Text(), nullable=True))
        if "removed_at" not in have:
            table.add_column(sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    raise NotImplementedError("Never back: restore a backup instead (a downgrade would drop data)")
