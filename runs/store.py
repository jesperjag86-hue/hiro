"""HIRO's database: every PDF, every run and every read of it, in one place.

PostgreSQL in Docker and on Azure (Azure Database for PostgreSQL), SQLite for
tests and local development; the same code for both (SQLAlchemy Core).

    documents  one row per distinct PDF (its SHA-256), with the PDF itself
    runs       one row per PDF received from the mailbox; its id is also the task id
               on Horizon's board, so the card's link (/runs/<id>) finds it here, and
               task_short_id is the number on the card (#by6f; Horizon: /t/by6f).
               Status: STAGED (waiting) -> RUNNING -> READY -> STORED
    reads      one row per time a run's PDF was read (Read again adds one): when,
               with which settings (hyperparams.py), the pipeline's whole answer,
               the one line for the board, or why it failed. Nothing is overwritten.
    outbox     the updates for Horizon, sent in order (runs/horizon.py)
    insurers   the premium index: per insurer and year, how much a premium may rise to the
               next year (lowest and highest increase in percent), and its names on invoices
    last_year_premiums  per insurer, policy and year: the premium before tax, to check a
               premium invoice against the index (runs/premiums.py); storing a premium
               invoice adds its premiums for the next year's check
    premium_changes  every change to insurers or last_year_premiums: what, old and new
               value, who and when (the /premiums page, or a stored invoice)
    corrections  values an employee corrected before storing (runs/corrections.py): per
               run and read, the field, the value read and the value corrected, who, when
    customer_letters  letters to the policyholder about premiums outside the index
               (runs/letters.py), as sent, with who sent them and when
    tax_rules, commission_rates, payment_accounts  the rules of the invoice checks
               (runs/checks.py): tax rate per country and cover, the broker's commission
               per insurer and cover, the insurers' known payment accounts
    schema_version  which of the migrations below this database has had
    run_results  a view: one row per finished read, with the invoice's values as
               columns (dates, currency, net, VAT, total) - for queries and exports
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any

from sqlalchemy import (
    JSON,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    LargeBinary,
    MetaData,
    Numeric,
    String,
    Table,
    Text,
    UniqueConstraint,
    create_engine,
    delete,
    func,
    insert,
    inspect,
    select,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Engine, make_url

from .premiums import PremiumIndexDefaults, check_premiums, find_insurer


def now() -> datetime:
    return datetime.now(UTC)


def iso_ms(value: datetime | None) -> str | None:
    """Like iso(), to the millisecond."""
    if value is None:
        return None
    if value.tzinfo is None:  # SQLite returns naive datetimes: they are UTC
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat(timespec="milliseconds")


def iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:  # SQLite returns naive datetimes: they are UTC
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat(timespec="seconds")


def new_run_id() -> str:
    return f"hiro-{now():%Y%m%d}-{secrets.token_hex(4)}"


def engine_for(database_url: str) -> Engine:
    """postgresql://... (psycopg driver) or sqlite:///path. A SQLite file's folder is created."""
    url = make_url(database_url)
    if url.drivername in ("postgresql", "postgres"):
        url = url.set(drivername="postgresql+psycopg")
    if url.get_backend_name() == "sqlite" and url.database and url.database != ":memory:":
        Path(url.database).parent.mkdir(parents=True, exist_ok=True)
    return create_engine(url, pool_pre_ping=True)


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
        Column("content", LargeBinary, nullable=False),  # the PDF itself
        Column("created_at", when, nullable=False),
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
    Table("schema_version", md, Column("version", Integer, nullable=False))
    return Schema(md, documents, runs, reads, outbox, insurers, last_year_premiums, premium_changes, corrections,
                  customer_letters, tax_rules, commission_rates, payment_accounts)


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


def results_view(dialect: str) -> list[str]:
    """run_results: one row per finished read, the invoice's values as columns."""
    create = ["DROP VIEW IF EXISTS run_results", "CREATE VIEW run_results AS"]  # recreated on every start
    if dialect == "postgresql":
        value = "x.answer->'invoice'->'values'->>'{}'"
        number = "(" + value + ")::numeric"
        source = "r.source->>'{}'"
    else:
        value = "json_extract(x.answer, '$.invoice.values.{}')"
        number = value
        source = "json_extract(r.source, '$.{}')"
    columns = ",\n  ".join([
        "r.id AS run_id", "r.task_short_id", "r.title AS file_name", "r.document_sha256 AS pdf_sha256", "r.mail_id",
        source.format("from") + " AS mail_from", source.format("subject") + " AS mail_subject",
        "x.number AS read_number", "x.started_at", "x.finished_at", "x.outcome", "x.settings_hash",
        value.format("invoice_date") + " AS invoice_date", value.format("due_date") + " AS due_date",
        value.format("currency") + " AS currency", number.format("net") + " AS net",
        number.format("vat") + " AS vat", number.format("total") + " AS total",
        (("x.result->>'summary'" if dialect == "postgresql" else "json_extract(x.result, '$.summary')") + " AS summary"),
        "x.result", "x.error", "r.status AS run_status", "r.stored_at",
        "x.number = (SELECT MAX(y.number) FROM reads y WHERE y.run_id = r.id AND y.finished_at IS NOT NULL) AS latest",
    ])
    body = f"SELECT\n  {columns}\nFROM runs r JOIN reads x ON x.run_id = r.id\nWHERE x.finished_at IS NOT NULL"
    return create[:-1] + [f"{create[-1]}\n{body}"]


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


@dataclass(frozen=True)
class Read:
    number: int
    started_at: str | None
    finished_at: str | None
    outcome: str | None
    settings_hash: str | None
    result: dict[str, Any] | None  # summary, outcome, values, problems, error
    error: str | None


@dataclass(frozen=True)
class Run:
    id: str
    title: str
    status: str
    source: dict[str, Any] | None
    result: dict[str, Any] | None  # the latest read's result: summary, outcome, values, problems, error
    error: str | None
    created_at: str | None
    stored_at: str | None
    pdf_sha256: str
    task_short_id: str | None = None  # the card's number in Horizon (#by6f)
    history: list[Read] = field(default_factory=list)  # every read, oldest first
    answer: dict[str, Any] | None = None  # the latest finished read's answer (only for one run)
    stored_by: str | None = None  # who pressed Store

    @property
    def mail_id(self) -> str | None:
        return (self.source or {}).get("mail_id")

    @property
    def finished(self) -> list[Read]:
        return [r for r in self.history if r.finished_at]

    def to_json(self) -> dict[str, Any]:
        labels = {"STAGED": "Waiting", "RUNNING": "Reading", "READY": "Ready to store", "STORED": "Stored"}
        latest = self.history[-1] if self.history else None
        done = self.finished[-1] if self.finished else None
        return {
            "id": self.id,
            "task_short_id": self.task_short_id,
            "title": self.title,
            "status": self.status,
            "status_label": labels.get(self.status, self.status),
            "source": self.source,
            "answer": self.answer,
            "result": self.result,
            "error": self.error,
            "reads": len(self.finished),
            "history": [r.__dict__ for r in self.history],
            "settings_hash": done.settings_hash if done else None,
            "pdf_sha256": self.pdf_sha256,
            "pdf_url": f"/api/runs/{self.id}/pdf",
            "created_at": self.created_at,
            "started_at": latest.started_at if latest else None,
            "ready_at": done.finished_at if done else None,
            "stored_at": self.stored_at,
            "stored_by": self.stored_by,
        }


class RunStore:
    def __init__(self, database_url: str):
        self.engine = engine_for(database_url)
        self.t = schema()
        new_database = not inspect(self.engine).has_table("runs")
        with self.engine.begin() as c:  # the view depends on the tables: rebuilt below
            c.execute(text("DROP VIEW IF EXISTS run_results"))
        self.t.metadata.create_all(self.engine)  # creates missing tables; never drops anything
        add_missing_columns(self.engine, self.t.metadata)  # columns added in later versions
        self.migrated = migrate(self.engine, new_database)  # changes to existing columns
        with self.engine.begin() as c:
            for statement in results_view(self.engine.dialect.name):
                c.execute(text(statement))

    # ---- runs ----
    def add(self, title: str, pdf: bytes, source: dict[str, Any] | None) -> Run:
        """A PDF from the mailbox: stored once per distinct PDF, and a new run (STAGED)."""
        digest, run_id = sha256(pdf).hexdigest(), new_run_id()
        t = self.t
        with self.engine.begin() as c:
            if not c.execute(select(t.documents.c.sha256).where(t.documents.c.sha256 == digest)).first():
                c.execute(insert(t.documents).values(
                    sha256=digest, file_name=title, size_bytes=len(pdf), content=pdf, created_at=now()))
            c.execute(insert(t.runs).values(
                id=run_id, document_sha256=digest, title=title, status="STAGED",
                mail_id=(source or {}).get("mail_id"), source=source, created_at=now()))
        return self.get(run_id)  # type: ignore[return-value]

    def pdf(self, run_id: str) -> bytes | None:
        t = self.t
        with self.engine.connect() as c:
            row = c.execute(
                select(t.documents.c.content).join(t.runs, t.runs.c.document_sha256 == t.documents.c.sha256)
                .where(t.runs.c.id == run_id)
            ).first()
        return bytes(row[0]) if row else None

    def _runs(self, c: Any, where: Any = None, limit: int | None = None, oldest_first: bool = False) -> list[Run]:
        t = self.t
        q = select(t.runs).order_by(t.runs.c.n if oldest_first else t.runs.c.n.desc())
        if where is not None:
            q = q.where(where)
        if limit:
            q = q.limit(limit)
        rows = c.execute(q).mappings().all()
        history: dict[str, list[Read]] = {r["id"]: [] for r in rows}
        if rows:
            reads = c.execute(
                select(t.reads.c.run_id, t.reads.c.number, t.reads.c.started_at, t.reads.c.finished_at,
                       t.reads.c.outcome, t.reads.c.settings_hash, t.reads.c.result, t.reads.c.error)
                .where(t.reads.c.run_id.in_(list(history))).order_by(t.reads.c.run_id, t.reads.c.number)
            ).mappings().all()
            for x in reads:
                history[x["run_id"]].append(Read(
                    x["number"], iso(x["started_at"]), iso(x["finished_at"]), x["outcome"],
                    x["settings_hash"], x["result"], x["error"]))
        return [
            Run(id=r["id"], title=r["title"], status=r["status"], source=r["source"], result=r["result"],
                error=r["error"], created_at=iso(r["created_at"]), stored_at=iso(r["stored_at"]),
                pdf_sha256=r["document_sha256"], task_short_id=r["task_short_id"], history=history[r["id"]],
                stored_by=r["stored_by"])
            for r in rows
        ]

    def get(self, run_id: str) -> Run | None:
        """One run, with its history and the latest finished read's whole answer."""
        t = self.t
        with self.engine.connect() as c:
            found = self._runs(c, t.runs.c.id == run_id)
            if not found:
                return None
            answer = c.execute(
                select(t.reads.c.answer).where(t.reads.c.run_id == run_id, t.reads.c.finished_at.is_not(None))
                .order_by(t.reads.c.number.desc()).limit(1)
            ).scalar()
        run = found[0]
        return Run(**{**run.__dict__, "answer": answer})

    def reads_for_flow(self, run_id: str) -> list[dict[str, Any]]:
        """Every read of a run, oldest first, with its settings and the pipeline's whole answer
        (each step's start, time, cache and tokens): the run's flow (runs/flow.py)."""
        t = self.t
        with self.engine.connect() as c:
            rows = c.execute(
                select(t.reads.c.number, t.reads.c.started_at, t.reads.c.finished_at, t.reads.c.outcome,
                       t.reads.c.settings_hash, t.reads.c.settings, t.reads.c.answer, t.reads.c.result, t.reads.c.error)
                .where(t.reads.c.run_id == run_id).order_by(t.reads.c.number)
            ).mappings().all()
        return [{**r, "started_at": iso_ms(r["started_at"]), "finished_at": iso_ms(r["finished_at"])} for r in rows]

    def flow_times(self, run_id: str) -> dict[str, Any]:
        """When the run arrived and was stored, and its corrections, to the millisecond (the
        flow puts them in order with the pipeline's steps; the rest of the API uses seconds)."""
        t = self.t
        with self.engine.connect() as c:
            run = c.execute(select(t.runs.c.created_at, t.runs.c.stored_at).where(t.runs.c.id == run_id)).first()
            rows = c.execute(select(t.corrections).where(t.corrections.c.run_id == run_id)
                             .order_by(t.corrections.c.n)).mappings().all()
        return {
            "created_at": iso_ms(run[0]) if run else None,
            "stored_at": iso_ms(run[1]) if run else None,
            "corrections": [{"field": r["field"], "read_value": r["read_value"], "new_value": r["new_value"],
                             "corrected_by": r["corrected_by"], "corrected_at": iso_ms(r["corrected_at"])} for r in rows],
        }

    def latest(self, limit: int = 100, mail_id: str | None = None, pdf_sha256: str | None = None) -> list[Run]:
        """The latest runs; only those from one mail, or of one PDF (every time it was received)."""
        t = self.t
        where = None
        if mail_id:
            where = t.runs.c.mail_id == mail_id
        if pdf_sha256:
            where = t.runs.c.document_sha256 == pdf_sha256
        with self.engine.connect() as c:
            return self._runs(c, where, limit)

    def waiting(self) -> list[Run]:
        """Runs to read, oldest first."""
        with self.engine.connect() as c:
            return self._runs(c, self.t.runs.c.status == "STAGED", oldest_first=True)

    def _move(self, run_id: str, frm: str, to: str, **values: Any) -> bool:
        t = self.t
        with self.engine.begin() as c:
            return c.execute(
                update(t.runs).where(t.runs.c.id == run_id, t.runs.c.status == frm).values(status=to, **values)
            ).rowcount > 0

    def start(self, run_id: str) -> bool:
        """STAGED -> RUNNING, and a new read. False if it is not waiting (taken, or deleted)."""
        t = self.t
        with self.engine.begin() as c:
            moved = c.execute(
                update(t.runs).where(t.runs.c.id == run_id, t.runs.c.status == "STAGED").values(status="RUNNING")
            ).rowcount
            if not moved:
                return False
            number = c.execute(select(func.count()).select_from(t.reads).where(t.reads.c.run_id == run_id)).scalar()
            c.execute(insert(t.reads).values(run_id=run_id, number=(number or 0) + 1, started_at=now()))
        return True

    def finish(self, run_id: str, answer: dict[str, Any] | None, result: dict[str, Any], error: str | None) -> bool:
        """RUNNING -> READY; the read gets its answer, settings and result. False if the run
        is gone (demo reset) or not running."""
        t = self.t
        settings = (answer or {}).get("settings") or {}
        kept = {k: v for k, v in answer.items() if k != "settings"} if answer is not None else None
        with self.engine.begin() as c:
            moved = c.execute(
                update(t.runs).where(t.runs.c.id == run_id, t.runs.c.status == "RUNNING")
                .values(status="READY", result=result, error=error)
            ).rowcount
            if not moved:
                return False
            c.execute(
                update(t.reads).where(t.reads.c.run_id == run_id, t.reads.c.finished_at.is_(None)).values(
                    finished_at=now(), outcome="failed" if error else (answer or {}).get("status"),
                    settings_hash=settings.get("hash"), settings=settings.get("params"),
                    answer=kept, result=result, error=error)
            )
        return True

    def read_again(self, run_id: str) -> bool:
        """READY -> STAGED: the PDF is read again (with the settings in hyperparams.py now);
        the earlier reads are kept."""
        return self._move(run_id, "READY", "STAGED")

    def store(self, run_id: str, by: str | None = None) -> bool:
        """READY -> STORED: an employee checked the result. False if it was not READY."""
        return self._move(run_id, "READY", "STORED", stored_at=now(), stored_by=by)

    def back_to_waiting(self, run_id: str | None = None) -> int:
        """RUNNING -> STAGED, dropping the unfinished read: one run (the pipeline could not be
        reached), or all of them (after a restart: they are read again)."""
        t = self.t
        running = select(t.runs.c.id).where(t.runs.c.status == "RUNNING")
        if run_id:
            running = running.where(t.runs.c.id == run_id)
        with self.engine.begin() as c:
            ids = list(c.execute(running).scalars())
            if not ids:
                return 0
            c.execute(delete(t.reads).where(t.reads.c.run_id.in_(ids), t.reads.c.finished_at.is_(None)))
            c.execute(update(t.runs).where(t.runs.c.id.in_(ids)).values(status="STAGED"))
        return len(ids)

    def set_task_short_id(self, run_id: str, short_id: str) -> None:
        """The card's number in Horizon, from Horizon's answer when the card was made or updated."""
        t = self.t
        with self.engine.begin() as c:
            c.execute(update(t.runs).where(t.runs.c.id == run_id, t.runs.c.task_short_id.is_distinct_from(short_id))
                      .values(task_short_id=short_id))

    def without_task_short_id(self) -> list[str]:
        """Runs whose card number is not known yet (made before HIRO stored it)."""
        t = self.t
        with self.engine.connect() as c:
            return list(c.execute(select(t.runs.c.id).where(t.runs.c.task_short_id.is_(None))).scalars())

    def open_count(self) -> int:
        with self.engine.connect() as c:
            return c.execute(select(func.count()).select_from(self.t.runs).where(self.t.runs.c.status != "STORED")).scalar() or 0

    def reset(self) -> None:
        """Demo reset: forgets every run, read, PDF and pending Horizon update, with their
        corrections and letters, and the premiums that stored invoices added."""
        t = self.t
        with self.engine.begin() as c:
            for table in (t.corrections, t.customer_letters, t.reads, t.outbox, t.runs, t.documents):
                c.execute(delete(table))
            c.execute(delete(t.last_year_premiums).where(t.last_year_premiums.c.source_run_id.is_not(None)))

    # ---- the premium index (runs/premiums.py) ----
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

    # ---- the rules of the checks (runs/checks.py) ----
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

    # ---- duplicates and due dates ----
    def other_runs_of(self, run_id: str, pdf_sha256: str, insurer: str | None,
                      invoice_number: str | None) -> list[dict[str, Any]]:
        """Other runs of the same PDF, or (from their latest result) the same insurer and invoice number."""
        t = self.t
        with self.engine.connect() as c:
            rows = c.execute(select(t.runs.c.id, t.runs.c.title, t.runs.c.task_short_id, t.runs.c.status,
                                    t.runs.c.document_sha256, t.runs.c.result, t.runs.c.created_at)
                             .where(t.runs.c.id != run_id).order_by(t.runs.c.n)).mappings().all()
        number = (invoice_number or "").strip().casefold()
        found = []
        for r in rows:
            values = (r["result"] or {}).get("values") or {}
            if r["document_sha256"] == pdf_sha256:
                reason = "the same PDF"
            elif (number and str(values.get("invoice_number") or "").strip().casefold() == number
                  and insurer and insurer.casefold() in str(values.get("issuer") or "").casefold()):
                reason = f"the same invoice number {invoice_number} from {insurer}"
            else:
                continue
            found.append({"id": r["id"], "title": r["title"], "task_short_id": r["task_short_id"],
                          "status": r["status"], "created_at": iso(r["created_at"]), "reason": reason})
        return found

    def ready_runs(self) -> list[Run]:
        return self._runs_where(self.t.runs.c.status == "READY")

    def _runs_where(self, where: Any) -> list[Run]:
        with self.engine.connect() as c:
            return self._runs(c, where)

    def due_warned(self, run_id: str) -> str | None:
        with self.engine.connect() as c:
            return c.execute(select(self.t.runs.c.due_warned).where(self.t.runs.c.id == run_id)).scalar()

    def set_due_warned(self, run_id: str, value: str) -> None:
        with self.engine.begin() as c:
            c.execute(update(self.t.runs).where(self.t.runs.c.id == run_id).values(due_warned=value))

    # ---- corrections (runs/corrections.py) ----
    def add_corrections(self, run_id: str, read_number: int, rows: list[dict[str, Any]], by: str | None) -> None:
        with self.engine.begin() as c:
            for row in rows:
                c.execute(insert(self.t.corrections).values(
                    run_id=run_id, read_number=read_number, field=row["field"], read_value=row.get("read_value"),
                    new_value=row["new_value"], corrected_by=by, corrected_at=now()))

    def corrections(self, run_id: str, read_number: int | None = None) -> list[dict[str, Any]]:
        t = self.t
        query = select(t.corrections).where(t.corrections.c.run_id == run_id)
        if read_number is not None:
            query = query.where(t.corrections.c.read_number == read_number)
        with self.engine.connect() as c:
            rows = c.execute(query.order_by(t.corrections.c.n)).mappings().all()
        return [{"read_number": r["read_number"], "field": r["field"], "read_value": r["read_value"],
                 "new_value": r["new_value"], "corrected_by": r["corrected_by"],
                 "corrected_at": iso(r["corrected_at"])} for r in rows]

    def correction_counts(self) -> dict[str, Any]:
        """For the accuracy per field: the runs read and stored, and per field how many of
        them an employee corrected."""
        t = self.t
        with self.engine.connect() as c:
            stored = c.execute(select(func.count()).select_from(t.runs).where(t.runs.c.status == "STORED")).scalar() or 0
            rows = c.execute(select(t.corrections.c.run_id, t.corrections.c.field)
                             .join(t.runs, t.runs.c.id == t.corrections.c.run_id)
                             .where(t.runs.c.status == "STORED")).all()
        return {"stored_runs": stored, "corrected": [(run_id, field) for run_id, field in rows]}

    # ---- letters to policyholders (runs/letters.py) ----
    def add_letter(self, run_id: str, subject: str, text: str, by: str | None) -> None:
        with self.engine.begin() as c:
            c.execute(insert(self.t.customer_letters).values(run_id=run_id, subject=subject, text=text, sent_by=by,
                                                             sent_at=now()))

    def letters(self, run_id: str) -> list[dict[str, Any]]:
        t = self.t
        with self.engine.connect() as c:
            rows = c.execute(select(t.customer_letters).where(t.customer_letters.c.run_id == run_id)
                             .order_by(t.customer_letters.c.n)).mappings().all()
        return [{"subject": r["subject"], "text": r["text"], "sent_by": r["sent_by"], "sent_at": iso(r["sent_at"])}
                for r in rows]

    # ---- outbox (updates for Horizon) ----
    def enqueue(self, method: str, path: str, body: dict[str, Any]) -> None:
        with self.engine.begin() as c:
            c.execute(insert(self.t.outbox).values(method=method, path=path, body=body, created_at=now(),
                                                   attempts=0, state="pending"))

    def pending(self) -> list[dict[str, Any]]:
        t = self.t
        with self.engine.connect() as c:
            rows = c.execute(select(t.outbox).where(t.outbox.c.state == "pending").order_by(t.outbox.c.n)).mappings().all()
        return [{**r, "next_attempt_at": iso(r["next_attempt_at"])} for r in rows]

    def outbox_result(self, n: int, state: str, attempts: int, error: str | None, next_attempt_at: str | None) -> None:
        t = self.t
        with self.engine.begin() as c:
            c.execute(update(t.outbox).where(t.outbox.c.n == n).values(
                state=state, attempts=attempts, last_error=error,
                next_attempt_at=datetime.fromisoformat(next_attempt_at) if next_attempt_at else None))

    def retry_now(self) -> None:
        t = self.t
        with self.engine.begin() as c:
            c.execute(update(t.outbox).where(t.outbox.c.state == "pending").values(next_attempt_at=None))
