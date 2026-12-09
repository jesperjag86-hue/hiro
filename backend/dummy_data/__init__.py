"""Dummy (synthetic, fictional) invoices for development and tests.

    uv run python -m dummy_data [--json-only] [folder]

basic.py      3 simple invoices (plain text lines) + bulk invoices for tests
realistic.py  6 realistic-looking invoices (logo, tables, totals box, footer)
insurance.py  3 insurance premium invoices (one line per policy: building, motor, ...)
answers.py    <name>.json next to each PDF: the correct extraction

Not part of the pipeline and not in the Docker image.
"""

from __future__ import annotations

from pathlib import Path


def make_all(data_dir: Path, json_only: bool = False) -> list[Path]:
    """All 12 dummy invoices plus their answer files. ``json_only``: write only
    the answer files and keep existing PDFs (a regenerated PDF has new bytes,
    so its cached results would not be reused)."""
    from .basic import make_samples
    from .insurance import make_insurance
    from .realistic import make_realistic

    return (make_samples(data_dir, json_only=json_only) + make_realistic(data_dir, json_only=json_only)
            + make_insurance(data_dir, json_only=json_only))
