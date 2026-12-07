"""Answer files: <name>.json next to each <name>.pdf with the correct extraction."""

from __future__ import annotations

import json
from pathlib import Path


def expected(invoice_date: str, due_date: str, currency: str, net: float, vat: float, total: float) -> dict:
    return {"invoice_date": invoice_date, "due_date": due_date, "currency": currency,
            "net": net, "vat": vat, "total": total}


def write_expected(pdf_path: Path, values: dict) -> Path:
    """The correct answer for an invoice, next to it: <name>.pdf -> <name>.json."""
    path = pdf_path.with_suffix(".json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(values, indent=2) + "\n", encoding="utf-8")
    return path
