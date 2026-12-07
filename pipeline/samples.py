"""Synthetic invoice PDFs for tests and demos. Never real invoices."""

from __future__ import annotations

from pathlib import Path

import pymupdf

def basic_samples() -> dict[str, list[str]]:
    """Relative PDF path -> text lines of the three basic sample invoices."""
    return {
        "acme_ab/invoice_2026_001.pdf": [
            "ACME AB",
            "Storgatan 12, 111 22 Stockholm, Sweden",
            "VAT no: SE556677889901",
            "",
            "INVOICE",
            "Invoice no: 2026-001",
            "Invoice date: 2026-11-03",
            "Due date: 2026-12-03",
            "Customer: Hiro ApS",
            "",
            "Consulting services, October 2026     10 h x 1,250.00",
            "",
            "Subtotal: 12,500.00 SEK",
            "VAT 25%: 3,125.00 SEK",
            "Total: 15,625.00 SEK",
        ],
        "acme_ab/invoice_2026_002.pdf": [
            "ACME AB",
            "VAT no: SE556677889901",
            "",
            "INVOICE",
            "Invoice no: 2026-002",
            "Invoice date: 15.11.2026",
            "Payment due: 15.12.2026",
            "",
            "Software licence, 12 months",
            "",
            "Net amount: 8,000.00 SEK",
            "VAT (25%): 2,000.00 SEK",
            "Amount due: 10,000.00 SEK",
        ],
        "nordic_supply/invoice_8841.pdf": [
            "Nordic Supply ApS",
            "Industrivej 4, 8000 Aarhus C",
            "CVR: 12345678",
            "",
            "FAKTURA",
            "Fakturanr.: 8841",
            "Fakturadato: 21-11-2026",
            "Forfaldsdato: 05-12-2026",
            "",
            "Kontorartikler",
            "",
            "Subtotal ekskl. moms: 1.234,56 kr.",
            "Moms 25%: 308,64 kr.",
            "I alt: 1.543,20 DKK",
        ],
    }


def write_invoice_pdf(path: Path, lines: list[str]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    page = doc.new_page()
    y = 72
    for line in lines:
        if line:
            page.insert_text((72, y), line, fontsize=11)
        y += 16
    doc.save(path, garbage=4, deflate=True)
    doc.close()
    return path


def make_samples(data_dir: Path) -> list[Path]:
    return [write_invoice_pdf(data_dir / rel, lines) for rel, lines in basic_samples().items()]


def make_bulk(data_dir: Path, n: int, company: str = "bulk_co") -> list[Path]:
    """n distinct invoices (distinct bytes, so distinct cache keys)."""
    paths = []
    for i in range(n):
        net = 1000 + i * 10
        lines = [
            f"{company.upper()} LTD",
            "INVOICE",
            f"Invoice no: B-{i:04d}",
            f"Invoice date: 2026-10-{1 + i % 28:02d}",
            f"Due date: 2026-11-{1 + i % 28:02d}",
            f"Subtotal: {net:.2f} EUR",
            f"VAT 25%: {net * 0.25:.2f} EUR",
            f"Total: {net * 1.25:.2f} EUR",
        ]
        paths.append(write_invoice_pdf(data_dir / company / f"invoice_{i:04d}.pdf", lines))
    return paths
