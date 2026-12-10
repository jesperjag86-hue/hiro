"""HIRO's tables: what it stores. Every change is also a revision in alembic/versions/ (upgrade.py)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from hashlib import sha256

from sqlalchemy import Column, DateTime, Float, ForeignKey, Integer, JSON, LargeBinary, MetaData, Numeric, String, Table, Text, text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB


@dataclass(frozen=True)
class Schema:
    metadata: MetaData
    documents: Table
    runs: Table
    reads: Table
    outbox: Table
    insurers: Table
    last_year_premiums: Table
    premium_changes: Table
    corrections: Table
    customer_letters: Table
    tax_rules: Table
    commission_rates: Table
    payment_accounts: Table


def schema() -> Schema:
    md = MetaData()
    as_json = JSON().with_variant(JSONB(), "postgresql")  # JSONB: queryable in PostgreSQL
    when = DateTime(timezone=True)
    documents = Table(
        "documents", md,
        Column("sha256", String(64), primary_key=True),  # the PDF's fingerprint: the same PDF, the same row
        Column("file_name", Text, nullable=False),  # as first received
        Column("size_bytes", Integer, nullable=False),
        Column("content", LargeBinary),  # the PDF itself, unless it is in the document store
        Column("location", Text),  # where it is in the document store (DOCUMENTS_URL; database/documents.py)
        Column("created_at", when, nullable=False),
        Column("removed_at", when),  # retention removed the bytes (DOCUMENT_RETENTION_DAYS); the row stays
    )
    runs = Table(
        "runs", md,
        Column("n", Integer, primary_key=True, autoincrement=True),  # order of arrival
        Column("id", String(40), nullable=False, unique=True),  # also the task id in Horizon
        Column("task_short_id", String(8), index=True),  # the card's number in Horizon (#by6f), once known
        Column("document_sha256", String(64), ForeignKey("documents.sha256"), nullable=False, index=True),
        Column("title", Text, nullable=False),  # the file name in the mail
        Column("status", String(10), nullable=False, index=True),  # STAGED | RUNNING | READY | STORED
        Column("mail_id", String(100), index=True),
        Column("source", as_json),  # the mail it came from: mail_id, from, subject, url
        Column("result", as_json),  # the latest read's result: summary (the card's line), outcome, values, problems, error
        Column("error", Text),  # the latest read's error, if it failed
        Column("created_at", when, nullable=False),
        Column("stored_at", when),  # when an employee pressed Store
        Column("stored_by", Text),  # who pressed it (the name on the page)
        Column("due_warned", String(40)),  # the due date warning last put on the card (status and day)
    )
    reads = Table(
        "reads", md,
        Column("n", Integer, primary_key=True, autoincrement=True),
        Column("run_id", String(40), ForeignKey("runs.id", ondelete="CASCADE"), nullable=False, index=True),
        Column("number", Integer, nullable=False),  # 1 = the first read, 2 = Read again, ...
        Column("started_at", when, nullable=False),
        Column("finished_at", when),  # empty while it is being read
        Column("outcome", String(10)),  # ok | partial | failed
        Column("settings_hash", String(16), index=True),  # the same hyperparams.py, the same hash
        Column("settings", as_json),  # hyperparams.py as used for this read
        Column("answer", as_json),  # the pipeline's answer: invoice values, problems, steps
        Column("result", as_json),  # summary (the card's line), outcome, values, problems, error
        Column("error", Text),
        UniqueConstraint("run_id", "number"),
    )
    outbox = Table(
        "outbox", md,
        Column("n", Integer, primary_key=True, autoincrement=True),
        Column("method", String(8), nullable=False),
        Column("path", Text, nullable=False),
        Column("body", as_json, nullable=False),
        Column("created_at", when, nullable=False),
        Column("attempts", Integer, nullable=False, default=0),
        Column("next_attempt_at", when),
        Column("last_error", Text),
        Column("state", String(10), nullable=False, default="pending"),  # pending | sent | failed
    )
    insurers = Table(
        "insurers", md,
        Column("n", Integer, primary_key=True, autoincrement=True),
        Column("name", String(100), nullable=False),  # short name, as in last_year_premiums: Tryg
        Column("index_year", Integer, nullable=False),  # the increase from this year to the next
        Column("country", String(40)),
        Column("increase_min_pct", Float, nullable=False),  # the range a premium may rise, in percent
        Column("increase_max_pct", Float, nullable=False),
        Column("aliases", as_json),  # other names on invoices: ["Tryg Forsikring A/S"]
        Column("updated_at", when, nullable=False),
        UniqueConstraint("name", "index_year"),
    )
    last_year_premiums = Table(
        "last_year_premiums", md,
        Column("n", Integer, primary_key=True, autoincrement=True),
        Column("insurer", String(100), nullable=False, index=True),  # insurers.name
        Column("policy_number", String(60), nullable=False),
        Column("year", Integer, nullable=False),
        Column("premium", Numeric(14, 2), nullable=False),  # before tax
        Column("currency", String(3)),
        Column("policyholder", Text),
        Column("description", Text),  # the cover and what is insured
        Column("updated_at", when, nullable=False),
        Column("source_run_id", String(40)),  # the stored invoice it came from; empty: typed in or sample
        UniqueConstraint("insurer", "policy_number", "year"),
    )
    premium_changes = Table(
        "premium_changes", md,
        Column("n", Integer, primary_key=True, autoincrement=True),
        Column("table_name", String(30), nullable=False),  # insurers | last_year_premiums
        Column("item", Text, nullable=False),  # Tryg 2026 | Tryg 40-118-0233 2026
        Column("field", String(40), nullable=False),  # increase_max_pct, premium, ... or "added" / "deleted"
        Column("old_value", as_json),
        Column("new_value", as_json),
        Column("changed_by", Text),
        Column("source", Text),  # page | run <id>
        Column("changed_at", when, nullable=False),
    )
    corrections = Table(
        "corrections", md,
        Column("n", Integer, primary_key=True, autoincrement=True),
        Column("run_id", String(40), ForeignKey("runs.id", ondelete="CASCADE"), nullable=False, index=True),
        Column("read_number", Integer, nullable=False),  # the read it corrects
        Column("field", String(60), nullable=False),  # total, due_date, lines.3.premium
        Column("read_value", as_json),  # what the pipeline read
        Column("new_value", as_json),
        Column("corrected_by", Text),
        Column("corrected_at", when, nullable=False),
    )
    customer_letters = Table(
        "customer_letters", md,
        Column("n", Integer, primary_key=True, autoincrement=True),
        Column("run_id", String(40), ForeignKey("runs.id", ondelete="CASCADE"), nullable=False, index=True),
        Column("subject", Text, nullable=False),
        Column("text", Text, nullable=False),  # as sent
        Column("sent_by", Text),
        Column("sent_at", when, nullable=False),
    )
    tax_rules = Table(
        "tax_rules", md,
        Column("n", Integer, primary_key=True, autoincrement=True),
        Column("country", String(40), nullable=False),
        Column("cover", String(40), nullable=False),  # building, motor, ..., fee, discount
        Column("rate_pct", Float),  # empty: the tax cannot be checked from the invoice
        Column("note", Text),
        Column("updated_at", when, nullable=False),
        UniqueConstraint("country", "cover"),
    )
    commission_rates = Table(
        "commission_rates", md,
        Column("n", Integer, primary_key=True, autoincrement=True),
        Column("insurer", String(100), nullable=False),  # * = every insurer
        Column("cover", String(40), nullable=False),  # * = every cover
        Column("rate_pct", Float, nullable=False),
        Column("updated_at", when, nullable=False),
        UniqueConstraint("insurer", "cover"),
    )
    payment_accounts = Table(
        "payment_accounts", md,
        Column("n", Integer, primary_key=True, autoincrement=True),
        Column("insurer", String(100), nullable=False),
        Column("account", Text, nullable=False),
        Column("note", Text),
        Column("updated_at", when, nullable=False),
        UniqueConstraint("insurer", "account"),
    )
    return Schema(md, documents, runs, reads, outbox, insurers, last_year_premiums, premium_changes, corrections,
                  customer_letters, tax_rules, commission_rates, payment_accounts)
