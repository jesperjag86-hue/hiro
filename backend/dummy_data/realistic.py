"""Realistic-looking synthetic invoices: logo, address blocks, line-item
table, totals box and footer. All companies, people, addresses and bank
details are fictional.

    uv run python -m dummy_data
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import pymupdf

from .answers import write_expected



@dataclass(frozen=True)
class InvoicePageStyle:
    width: float = 595  # A4 in points
    height: float = 842
    left: float = 50
    right: float = 545
    grey: tuple[float, float, float] = (0.42, 0.45, 0.5)
    dark: tuple[float, float, float] = (0.12, 0.14, 0.17)
    rule: tuple[float, float, float] = (0.8, 0.82, 0.85)


def _cents(x: Decimal) -> Decimal:
    return x.quantize(Decimal("0.01"), ROUND_HALF_UP)


# ---------------------------------------------------------------- formatting

def money_en(x: Decimal) -> str:  # 12,500.00
    return f"{x:,.2f}"


def money_dot(x: Decimal) -> str:  # 12.500,00
    return f"{x:,.2f}".replace(",", "#").replace(".", ",").replace("#", ".")


def money_space(x: Decimal) -> str:  # 12 500,00
    return f"{x:,.2f}".replace(",", " ").replace(".", ",")


def d_iso(d: date) -> str:
    return d.isoformat()


def d_dash(d: date) -> str:
    return d.strftime("%d-%m-%Y")


def d_dot(d: date) -> str:
    return d.strftime("%d.%m.%Y")


def d_short(d: date) -> str:  # 3 Nov 2026
    return f"{d.day} {calendar.month_abbr[d.month]} {d.year}"


def d_long(d: date) -> str:  # 3 November 2026
    return f"{d.day} {calendar.month_name[d.month]} {d.year}"


def d_us(d: date) -> str:  # November 3, 2026
    return f"{calendar.month_name[d.month]} {d.day}, {d.year}"


# ---------------------------------------------------------------- spec

@dataclass
class Labels:
    title: str
    bill_to: str
    number: str
    issue: str
    due: str
    reference: str
    description: str
    qty: str
    unit_price: str
    amount: str
    net: str
    vat: str  # may contain {rate}
    total: str
    payment: str


@dataclass
class InvoiceSpec:
    folder: str
    filename: str
    color: tuple[float, float, float]
    seller: list[str]  # name first
    footer: list[str]
    customer: list[str]
    number: str
    reference: str
    issued: date
    due: date
    currency: str
    vat_rate: Decimal
    items: list[tuple[str, Decimal, Decimal]]  # description, qty, unit price
    labels: Labels
    payment_lines: list[str]
    fmt_money: object = money_en
    fmt_date: object = d_iso
    currency_after: bool = True  # "1 234,00 SEK" vs "USD 1,234.00"
    notes: list[str] = field(default_factory=list)

    @property
    def net(self) -> Decimal:
        return sum(_cents(q * p) for _, q, p in self.items)

    @property
    def vat(self) -> Decimal:
        return _cents(self.net * self.vat_rate / 100)

    @property
    def total(self) -> Decimal:
        return self.net + self.vat

    def expected(self) -> dict:
        return {
            "invoice_date": self.issued.isoformat(),
            "due_date": self.due.isoformat(),
            "currency": self.currency,
            "net": float(self.net),
            "vat": float(self.vat),
            "total": float(self.total),
        }


def sample_specs() -> list[InvoiceSpec]:
    """The six fictional invoices."""
    D = Decimal
    return [
        InvoiceSpec(
            folder="kobberkilde_aps",
            filename="faktura_10427.pdf",
            color=(0.72, 0.36, 0.18),
            seller=["Kobberkilde ApS", "Smedegade 14, 2. sal", "8000 Aarhus C", "Danmark"],
            footer=["Kobberkilde ApS", "CVR 39 81 52 07", "Smedegade 14, 8000 Aarhus C",
                    "faktura@kobberkilde.example", "+45 86 12 34 56"],
            customer=["Hiro ApS", "Att.: Bogholderiet", "Vestergade 3", "1456 København K"],
            number="10427",
            reference="Ordre 5521 / M. Holm",
            issued=date(2026, 11, 21),
            due=date(2026, 12, 5),
            currency="DKK",
            vat_rate=D("25"),
            items=[
                ("Kontorstol, ergonomisk model K-40", D("4"), D("2195.00")),
                ("Hæve-sænkebord 160x80 cm", D("2"), D("3849.00")),
                ("Montering og levering", D("1"), D("950.00")),
                ("Kabelbakke, sort", D("6"), D("129.95")),
            ],
            labels=Labels("FAKTURA", "Faktureres til", "Fakturanr.", "Fakturadato", "Forfaldsdato",
                          "Reference", "Beskrivelse", "Antal", "Enhedspris", "Beløb",
                          "Subtotal ekskl. moms", "Moms {rate}%", "I alt DKK", "Betalingsoplysninger"),
            payment_lines=["Betalingsbetingelser: 14 dage", "Reg.nr. 1551  Kontonr. 0004 921 837",
                           "Angiv fakturanr. 10427 ved betaling"],
            fmt_money=money_dot,
            fmt_date=d_dash,
        ),
        InvoiceSpec(
            folder="fjallgren_konsult_ab",
            filename="faktura_2026-0318.pdf",
            color=(0.13, 0.38, 0.55),
            seller=["Fjällgren Konsult AB", "Sveavägen 88", "113 59 Stockholm", "Sverige"],
            footer=["Fjällgren Konsult AB", "Org.nr 559183-4402", "Momsreg.nr SE559183440201",
                    "Godkänd för F-skatt", "Bankgiro 5521-0937"],
            customer=["Hiro ApS", "Vestergade 3", "1456 København K", "Danmark"],
            number="2026-0318",
            reference="Er ref: Anna Lind",
            issued=date(2026, 11, 3),
            due=date(2026, 12, 3),
            currency="SEK",
            vat_rate=D("25"),
            items=[
                ("Konsulttimmar, systemarkitektur (oktober)", D("32"), D("1350.00")),
                ("Workshop, datamodellering", D("1"), D("9800.00")),
                ("Resekostnader Stockholm-Köpenhamn", D("1"), D("2460.00")),
            ],
            labels=Labels("FAKTURA", "Fakturamottagare", "Fakturanummer", "Fakturadatum", "Förfallodatum",
                          "Referens", "Beskrivning", "Antal", "À-pris", "Belopp",
                          "Summa exkl. moms", "Moms {rate} %", "Att betala SEK", "Betalningsinformation"),
            payment_lines=["Betalningsvillkor: 30 dagar", "Bankgiro 5521-0937",
                           "OCR-nummer 20260318004"],
            fmt_money=money_space,
            fmt_date=d_iso,
        ),
        InvoiceSpec(
            folder="brattli_verksted_as",
            filename="faktura_77204.pdf",
            color=(0.2, 0.45, 0.3),
            seller=["Brattli Verksted AS", "Industriveien 21", "7080 Heimdal", "Norge"],
            footer=["Brattli Verksted AS", "Org.nr. 921 774 315 MVA", "Foretaksregisteret",
                    "post@brattli-verksted.example", "Kontonr. 1503.27.88412"],
            customer=["Hiro ApS", "Vestergade 3", "1456 København K", "Danmark"],
            number="77204",
            reference="Deres ref: Lars Øien",
            issued=date(2026, 10, 28),
            due=date(2026, 11, 11),
            currency="NOK",
            vat_rate=D("25"),
            items=[
                ("Service av hydraulikkpumpe HP-220", D("1"), D("6400.00")),
                ("Arbeidstimer mekaniker", D("7.5"), D("890.00")),
                ("Pakningssett, originale deler", D("2"), D("1245.50")),
                ("Miljøavgift, spillolje", D("1"), D("185.00")),
            ],
            labels=Labels("FAKTURA", "Fakturamottaker", "Fakturanummer", "Fakturadato", "Forfallsdato",
                          "Referanse", "Beskrivelse", "Antall", "Enhetspris", "Beløp",
                          "Sum eks. mva", "Mva {rate} %", "Å betale NOK", "Betalingsinformasjon"),
            payment_lines=["Betalingsfrist: 14 dager", "Kontonummer 1503.27.88412",
                           "KID 7720400019"],
            fmt_money=money_space,
            fmt_date=d_dot,
        ),
        InvoiceSpec(
            folder="halcyon_data_gmbh",
            filename="INV-HD-26-1187.pdf",
            color=(0.36, 0.25, 0.6),
            seller=["Halcyon Data GmbH", "Lindenstraße 42", "10969 Berlin", "Germany"],
            footer=["Halcyon Data GmbH", "Amtsgericht Charlottenburg HRB 214587",
                    "VAT ID DE318874120", "Managing director: J. Weber", "billing@halcyon-data.example"],
            customer=["Hiro ApS", "Vestergade 3", "1456 Copenhagen K", "Denmark"],
            number="INV-HD-26-1187",
            reference="PO 4471",
            issued=date(2026, 11, 12),
            due=date(2026, 12, 12),
            currency="EUR",
            vat_rate=D("19"),
            items=[
                ("Data platform licence, Team tier (12 months)", D("1"), D("14400.00")),
                ("Additional seats", D("5"), D("240.00")),
                ("Onboarding and migration support", D("16"), D("165.00")),
            ],
            labels=Labels("INVOICE", "Bill to", "Invoice no.", "Invoice date", "Due date",
                          "Customer PO", "Description", "Qty", "Unit price", "Amount",
                          "Subtotal", "VAT {rate}%", "Total EUR", "Payment details"),
            payment_lines=["Payment terms: 30 days", "IBAN DE21 1001 0010 0948 2213 77  BIC PBNKDEFFXXX",
                           "Please quote INV-HD-26-1187 with your payment"],
            fmt_money=money_dot,
            fmt_date=d_short,
        ),
        InvoiceSpec(
            folder="thornbury_vale_ltd",
            filename="TV-005812.pdf",
            color=(0.1, 0.24, 0.35),
            seller=["Thornbury & Vale Ltd", "Unit 4, Merchant's Yard", "Bristol BS1 6QA", "United Kingdom"],
            footer=["Thornbury & Vale Ltd", "Registered in England and Wales No. 11834562",
                    "VAT Reg. No. GB 318 4471 09", "accounts@thornburyvale.example"],
            customer=["Hiro ApS", "Vestergade 3", "1456 Copenhagen K", "Denmark"],
            number="TV-005812",
            reference="Project Lighthouse",
            issued=date(2026, 11, 6),
            due=date(2026, 12, 6),
            currency="GBP",
            vat_rate=D("20"),
            items=[
                ("Brand identity refresh, phase 2", D("1"), D("6500.00")),
                ("Illustration set (12 assets)", D("12"), D("180.00")),
                ("Print-ready artwork preparation", D("6"), D("95.00")),
            ],
            labels=Labels("INVOICE", "Invoice to", "Invoice number", "Date of issue", "Payment due",
                          "Project", "Description", "Qty", "Rate", "Amount",
                          "Net total", "VAT @ {rate}%", "Total GBP", "How to pay"),
            payment_lines=["Payment terms: 30 days from date of issue",
                           "Sort code 20-45-77  Account 63018842",
                           "IBAN GB64 BARC 2045 7763 0188 42"],
            fmt_money=money_en,
            fmt_date=d_long,
        ),
        InvoiceSpec(
            folder="larkspur_analytics_inc",
            filename="invoice_LA-30917.pdf",
            color=(0.85, 0.47, 0.13),
            seller=["Larkspur Analytics Inc.", "2150 Market Street, Suite 400", "Denver, CO 80205", "USA"],
            footer=["Larkspur Analytics Inc.", "EIN 84-3317209", "ar@larkspur-analytics.example",
                    "+1 (303) 555-0147"],
            customer=["Hiro ApS", "Vestergade 3", "1456 Copenhagen K", "Denmark"],
            number="LA-30917",
            reference="Contract MSA-2026-11",
            issued=date(2026, 11, 3),
            due=date(2026, 12, 3),
            currency="USD",
            vat_rate=D("8.875"),
            items=[
                ("Forecasting model build (milestone 2)", D("1"), D("12000.00")),
                ("Data engineering hours", D("22"), D("175.00")),
                ("Cloud compute pass-through, October", D("1"), D("1384.27")),
            ],
            labels=Labels("INVOICE", "Billed to", "Invoice #", "Invoice Date", "Due Date",
                          "Contract", "Description", "Qty", "Unit Price", "Amount",
                          "Subtotal", "Tax ({rate}%)", "Total Due (USD)", "Remittance"),
            payment_lines=["Terms: 30 days. All amounts in USD.",
                           "ACH: First Prairie Bank, routing 102000021, account 4471920385",
                           "Reference LA-30917 on all payments"],
            fmt_money=money_en,
            fmt_date=d_us,
            currency_after=False,
        ),
    ]


# ---------------------------------------------------------------- drawing

def _width(text: str, size: float, bold: bool = False) -> float:
    return pymupdf.get_text_length(text, fontname="hebo" if bold else "helv", fontsize=size)


def _text(page, style: InvoicePageStyle, x, y, text, size=9.5, bold=False, color=None, align="left"):
    if align == "right":
        x -= _width(text, size, bold)
    page.insert_text((x, y), text, fontname="hebo" if bold else "helv", fontsize=size,
                     color=style.dark if color is None else color)


def _rate(rate: Decimal) -> str:
    s = format(rate.normalize(), "f")
    return s


def render(spec: InvoiceSpec, path: Path, style: InvoicePageStyle | None = None) -> Path:
    style = style or InvoicePageStyle()
    lab = spec.labels
    c = spec.color
    light = tuple(1 - (1 - v) * 0.1 for v in c)
    money = spec.fmt_money

    def cur(x: Decimal) -> str:
        return f"{money(x)} {spec.currency}" if spec.currency_after else f"{spec.currency} {money(x)}"

    doc = pymupdf.open()
    page = doc.new_page(width=style.width, height=style.height)

    # Accent bar and logo
    page.draw_rect(pymupdf.Rect(0, 0, style.width, 8), color=None, fill=c, width=0)
    page.draw_rect(pymupdf.Rect(style.left, 36, style.left + 42, 78), color=None, fill=c, width=0, radius=0.18)
    initials = "".join(w[0] for w in spec.seller[0].replace("&", "").split()[:2]).upper()
    _text(page, style, style.left + 21 - _width(initials, 16, True) / 2, 63, initials, 16, True, (1, 1, 1))

    # Seller block
    _text(page, style, style.left + 54, 52, spec.seller[0], 15, True)
    for i, line in enumerate(spec.seller[1:]):
        _text(page, style, style.left + 54, 66 + i * 11, line, 8.5, color=style.grey)

    # Document title
    _text(page, style, style.right, 60, lab.title, 24, True, c, align="right")

    # Bill-to block (left) and meta block (right), sharing rows
    y0 = 150
    _text(page, style, style.left, y0, lab.bill_to.upper(), 7.5, True, style.grey)
    for i, line in enumerate(spec.customer):
        _text(page, style, style.left, y0 + 16 + i * 13, line, 9.5, bold=(i == 0))

    meta = [
        (lab.number, spec.number),
        (lab.issue, spec.fmt_date(spec.issued)),
        (lab.due, spec.fmt_date(spec.due)),
        (lab.reference, spec.reference.split(": ", 1)[-1]),
    ]
    page.draw_rect(pymupdf.Rect(330, y0 - 12, style.right, y0 + 58), color=None, fill=light, width=0)
    for i, (k, v) in enumerate(meta):
        y = y0 + 4 + i * 15
        _text(page, style, 340, y, k, 9, color=style.grey)
        _text(page, style, style.right - 10, y, v, 9, bold=(i < 3), align="right")

    # Line-item table
    ty = 260
    cols = {"qty": 360, "unit": 455, "amount": style.right - 8}
    page.draw_rect(pymupdf.Rect(style.left, ty - 14, style.right, ty + 6), color=None, fill=c, width=0)
    _text(page, style, style.left + 8, ty, lab.description, 8.5, True, (1, 1, 1))
    _text(page, style, cols["qty"], ty, lab.qty, 8.5, True, (1, 1, 1), "right")
    _text(page, style, cols["unit"], ty, lab.unit_price, 8.5, True, (1, 1, 1), "right")
    _text(page, style, cols["amount"], ty, lab.amount, 8.5, True, (1, 1, 1), "right")

    y = ty + 24
    for n, (desc, qty, price) in enumerate(spec.items):
        if n % 2 == 1:
            page.draw_rect(pymupdf.Rect(style.left, y - 13, style.right, y + 7), color=None, fill=light, width=0)
        qty_s = format(qty.normalize(), "f")
        if money is not money_en:
            qty_s = qty_s.replace(".", ",")
        _text(page, style, style.left + 8, y, desc, 9)
        _text(page, style, cols["qty"], y, qty_s, 9, align="right")
        _text(page, style, cols["unit"], y, money(price), 9, align="right")
        _text(page, style, cols["amount"], y, money(_cents(qty * price)), 9, align="right")
        y += 20
    page.draw_line((style.left, y - 8), (style.right, y - 8), color=style.rule, width=0.6)

    # Totals block (right side only, nothing on the left of these rows)
    y += 14
    _text(page, style, 340, y, lab.net, 9.5, color=style.grey)
    _text(page, style, style.right - 8, y, cur(spec.net), 9.5, align="right")
    y += 17
    _text(page, style, 340, y, lab.vat.format(rate=_rate(spec.vat_rate)), 9.5, color=style.grey)
    _text(page, style, style.right - 8, y, cur(spec.vat), 9.5, align="right")
    y += 12
    page.draw_rect(pymupdf.Rect(330, y, style.right, y + 26), color=None, fill=c, width=0)
    y += 17
    _text(page, style, 340, y, lab.total, 11, True, (1, 1, 1))
    _text(page, style, style.right - 8, y, money(spec.total), 11, True, (1, 1, 1), "right")

    # Payment details below totals
    y += 50
    _text(page, style, style.left, y, lab.payment.upper(), 7.5, True, style.grey)
    for i, line in enumerate(spec.payment_lines):
        _text(page, style, style.left, y + 15 + i * 13, line, 9)

    # Footer
    page.draw_line((style.left, 790), (style.right, 790), color=style.rule, width=0.6)
    footer = "  ·  ".join(spec.footer)
    size = 7
    while _width(footer, size) > style.right - style.left and size > 5:
        size -= 0.25
    _text(page, style, style.left, 805, footer.replace("·", "|"), size, color=style.grey)

    doc.set_metadata({
        "title": f"{lab.title.title()} {spec.number}",
        "author": spec.seller[0],
        "creator": "Invoicing",
        "producer": "Invoicing",
        "creationDate": pymupdf.get_pdf_now(),
    })
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(path, garbage=4, deflate=True)
    doc.close()
    return path


def make_realistic(
    data_dir: Path,
    specs: list[InvoiceSpec] | None = None,
    style: InvoicePageStyle | None = None,
    json_only: bool = False,
) -> list[Path]:
    """The realistic sample PDFs plus their expected-answer JSON files.
    ``json_only``: write only the JSON files (keeps existing PDFs, and so their cache keys)."""
    specs = sample_specs() if specs is None else specs
    written = []
    for s in specs:
        pdf = data_dir / s.folder / s.filename
        if not json_only:
            written.append(render(s, pdf, style))
        written.append(write_expected(pdf, s.expected()))
    return written
