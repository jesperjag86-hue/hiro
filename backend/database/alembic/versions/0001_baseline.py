"""The baseline: HIRO's tables as they were when Alembic took over (December 2026).

A database from before Alembic is brought to this shape by legacy.py and marked as here.

Revision 0001, the first. 2026-12-09
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = '0001'
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('commission_rates',
    sa.Column('n', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('insurer', sa.String(length=100), nullable=False),
    sa.Column('cover', sa.String(length=40), nullable=False),
    sa.Column('rate_pct', sa.Float(), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('n'),
    sa.UniqueConstraint('insurer', 'cover')
    )
    op.create_table('documents',
    sa.Column('sha256', sa.String(length=64), nullable=False),
    sa.Column('file_name', sa.Text(), nullable=False),
    sa.Column('size_bytes', sa.Integer(), nullable=False),
    sa.Column('content', sa.LargeBinary(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('sha256')
    )
    op.create_table('insurers',
    sa.Column('n', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('name', sa.String(length=100), nullable=False),
    sa.Column('index_year', sa.Integer(), nullable=False),
    sa.Column('country', sa.String(length=40), nullable=True),
    sa.Column('increase_min_pct', sa.Float(), nullable=False),
    sa.Column('increase_max_pct', sa.Float(), nullable=False),
    sa.Column('aliases', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('n'),
    sa.UniqueConstraint('name', 'index_year')
    )
    op.create_table('last_year_premiums',
    sa.Column('n', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('insurer', sa.String(length=100), nullable=False),
    sa.Column('policy_number', sa.String(length=60), nullable=False),
    sa.Column('year', sa.Integer(), nullable=False),
    sa.Column('premium', sa.Numeric(precision=14, scale=2), nullable=False),
    sa.Column('currency', sa.String(length=3), nullable=True),
    sa.Column('policyholder', sa.Text(), nullable=True),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('source_run_id', sa.String(length=40), nullable=True),
    sa.PrimaryKeyConstraint('n'),
    sa.UniqueConstraint('insurer', 'policy_number', 'year')
    )
    with op.batch_alter_table('last_year_premiums', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_last_year_premiums_insurer'), ['insurer'], unique=False)

    op.create_table('outbox',
    sa.Column('n', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('method', sa.String(length=8), nullable=False),
    sa.Column('path', sa.Text(), nullable=False),
    sa.Column('body', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('attempts', sa.Integer(), nullable=False),
    sa.Column('next_attempt_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_error', sa.Text(), nullable=True),
    sa.Column('state', sa.String(length=10), nullable=False),
    sa.PrimaryKeyConstraint('n')
    )
    op.create_table('payment_accounts',
    sa.Column('n', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('insurer', sa.String(length=100), nullable=False),
    sa.Column('account', sa.Text(), nullable=False),
    sa.Column('note', sa.Text(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('n'),
    sa.UniqueConstraint('insurer', 'account')
    )
    op.create_table('premium_changes',
    sa.Column('n', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('table_name', sa.String(length=30), nullable=False),
    sa.Column('item', sa.Text(), nullable=False),
    sa.Column('field', sa.String(length=40), nullable=False),
    sa.Column('old_value', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('new_value', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('changed_by', sa.Text(), nullable=True),
    sa.Column('source', sa.Text(), nullable=True),
    sa.Column('changed_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('n')
    )
    op.create_table('tax_rules',
    sa.Column('n', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('country', sa.String(length=40), nullable=False),
    sa.Column('cover', sa.String(length=40), nullable=False),
    sa.Column('rate_pct', sa.Float(), nullable=True),
    sa.Column('note', sa.Text(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('n'),
    sa.UniqueConstraint('country', 'cover')
    )
    op.create_table('runs',
    sa.Column('n', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('id', sa.String(length=40), nullable=False),
    sa.Column('task_short_id', sa.String(length=8), nullable=True),
    sa.Column('document_sha256', sa.String(length=64), nullable=False),
    sa.Column('title', sa.Text(), nullable=False),
    sa.Column('status', sa.String(length=10), nullable=False),
    sa.Column('mail_id', sa.String(length=100), nullable=True),
    sa.Column('source', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('result', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('error', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('stored_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('stored_by', sa.Text(), nullable=True),
    sa.Column('due_warned', sa.String(length=40), nullable=True),
    sa.ForeignKeyConstraint(['document_sha256'], ['documents.sha256'], ),
    sa.PrimaryKeyConstraint('n'),
    sa.UniqueConstraint('id')
    )
    with op.batch_alter_table('runs', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_runs_document_sha256'), ['document_sha256'], unique=False)
        batch_op.create_index(batch_op.f('ix_runs_mail_id'), ['mail_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_runs_status'), ['status'], unique=False)
        batch_op.create_index(batch_op.f('ix_runs_task_short_id'), ['task_short_id'], unique=False)

    op.create_table('corrections',
    sa.Column('n', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('run_id', sa.String(length=40), nullable=False),
    sa.Column('read_number', sa.Integer(), nullable=False),
    sa.Column('field', sa.String(length=60), nullable=False),
    sa.Column('read_value', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('new_value', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('corrected_by', sa.Text(), nullable=True),
    sa.Column('corrected_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['run_id'], ['runs.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('n')
    )
    with op.batch_alter_table('corrections', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_corrections_run_id'), ['run_id'], unique=False)

    op.create_table('customer_letters',
    sa.Column('n', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('run_id', sa.String(length=40), nullable=False),
    sa.Column('subject', sa.Text(), nullable=False),
    sa.Column('text', sa.Text(), nullable=False),
    sa.Column('sent_by', sa.Text(), nullable=True),
    sa.Column('sent_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['run_id'], ['runs.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('n')
    )
    with op.batch_alter_table('customer_letters', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_customer_letters_run_id'), ['run_id'], unique=False)

    op.create_table('reads',
    sa.Column('n', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('run_id', sa.String(length=40), nullable=False),
    sa.Column('number', sa.Integer(), nullable=False),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('outcome', sa.String(length=10), nullable=True),
    sa.Column('settings_hash', sa.String(length=16), nullable=True),
    sa.Column('settings', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('answer', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('result', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('error', sa.Text(), nullable=True),
    sa.ForeignKeyConstraint(['run_id'], ['runs.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('n'),
    sa.UniqueConstraint('run_id', 'number')
    )
    with op.batch_alter_table('reads', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_reads_run_id'), ['run_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_reads_settings_hash'), ['settings_hash'], unique=False)



def downgrade() -> None:
    raise NotImplementedError("Never back: restore a backup instead (a downgrade would drop data)")
