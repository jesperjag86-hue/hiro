"""The view run_results: one row per finished read, the values as columns, for queries and exports (and dbt later). Rebuilt by every upgrade (upgrade.py)."""

from __future__ import annotations




def results_view(dialect: str) -> list[str]:
    """run_results: one row per finished read, the invoice's values as columns."""
    create = ["DROP VIEW IF EXISTS run_results", "CREATE VIEW run_results AS"]  # recreated by every upgrade (upgrade.py)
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
