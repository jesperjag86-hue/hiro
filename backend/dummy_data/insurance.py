"""Insurance premium invoices: what an insurance broker receives for its clients.
Several policies per invoice (building, contents, motor, liability, ...), each
line with its policy number, insured object, period, premium, tax and amount,
then a discount or credit, a fee, the totals and the payment details. All
companies, people, addresses, registrations and bank details are fictional.

    uv run python -m dummy_data
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Callable

import pymupdf

from .answers import write_expected
from .realistic import InvoicePageStyle, _cents, _text, _width, d_dash, d_iso, d_short, money_dot, money_en, money_space


@dataclass(frozen=True)
class PolicyLine:
    cover: str  # building | contents | motor | liability | business_interruption | cargo |
    #             workers_compensation | cyber | fee | discount   (the same words in every language)
    description: str  # as printed
    policy_number: str | None
    insured_object: str | None
    start: date | None
    end: date | None
    premium: Decimal
    tax: Decimal

    @property
    def amount(self) -> Decimal:
        return self.premium + self.tax


@dataclass(frozen=True)
class InsuranceLabels:
    title: str
    policyholder: str
    number: str
    issued: str
    due: str
    customer_no: str
    broker: str
    policy: str
    cover: str
    period: str
    premium: str
    tax: str
    amount: str
    premium_total: str
    tax_total: str
    total: str
    payment: str


@dataclass
class InsuranceInvoiceSpec:
    folder: str
    filename: str
    color: tuple[float, float, float]
    insurer: list[str]  # name first
    footer: list[str]
    policyholder: list[str]  # name first
    customer_no: str
    broker: str
    number: str
    issued: date
    due: date  # the payment date
    currency: str
    lines: list[PolicyLine]
    labels: InsuranceLabels
    payment_account: str
    payment_reference: str  # what to quote when paying
    payment_lines: list[str]  # printed under the payment heading, after account and reference
    notes: list[str] = field(default_factory=list)
    reference_label: str = ""  # printed before the reference, e.g. "OCR "
    fmt_money: Callable[[Decimal], str] = money_en
    fmt_date: Callable[[date], str] = d_iso

    @property
    def premium_total(self) -> Decimal:
        return sum((x.premium for x in self.lines), Decimal("0"))

    @property
    def tax_total(self) -> Decimal:
        return sum((x.tax for x in self.lines), Decimal("0"))

    @property
    def total(self) -> Decimal:
        return sum((x.amount for x in self.lines), Decimal("0"))

    def expected(self) -> dict:
        """The answer file: what the pipeline must extract (InvoiceValues in pipeline/handoff.py).
        net = the premiums, vat = the insurance taxes (no VAT on insurance), total = to pay."""
        return {
            "invoice_date": self.issued.isoformat(),
            "due_date": self.due.isoformat(),
            "currency": self.currency,
            "net": float(self.premium_total),
            "vat": float(self.tax_total),
            "total": float(self.total),
            "issuer": self.insurer[0],
            "customer": self.policyholder[0],
            "invoice_number": self.number,
            "payment_reference": self.payment_reference,
            "payment_account": self.payment_account,
            "lines": [
                {
                    "cover": x.cover,
                    "description": x.description,
                    "policy_number": x.policy_number,
                    "insured_object": x.insured_object,
                    "period_start": x.start.isoformat() if x.start else None,
                    "period_end": x.end.isoformat() if x.end else None,
                    "premium": float(x.premium),
                    "tax": float(x.tax),
                    "amount": float(x.amount),
                }
                for x in self.lines
            ],
            "lines_total": float(self.total),
            "adds_up": True,
        }


def insurance_specs() -> list[InsuranceInvoiceSpec]:
    """The three sample insurance premium invoices: real insurers (Tryg, Länsförsäkringar,
    Aviva) so the premium index can check them; everything else on them is made up."""
    D = Decimal
    year = (date(2027, 1, 1), date(2027, 12, 31))

    def pct(premium: str, rate: str) -> Decimal:
        return _cents(D(premium) * D(rate) / 100)

    return [
        InsuranceInvoiceSpec(
            folder="tryg_forsikring",
            filename="praemieopkraevning_2026-118734.pdf",
            color=(0.05, 0.36, 0.45),
            insurer=["Tryg Forsikring A/S", "Strandvejen 210", "2900 Hellerup", "Danmark"],
            footer=["Tryg Forsikring A/S", "CVR 41 22 83 90", "Strandvejen 210, 2900 Hellerup",
                    "erhverv@tryg.example", "+45 70 20 31 31"],
            policyholder=["Vesterhavets Byggeselskab A/S", "Att.: Økonomi", "Havnegade 12", "6700 Esbjerg"],
            customer_no="880-41522",
            broker="Nordvind Assurance Partners A/S",
            number="2026-118734",
            issued=date(2026, 12, 1),
            due=date(2027, 1, 2),
            currency="DKK",
            lines=[
                PolicyLine("building", "Bygningsforsikring, erhverv", "40-118-0233",
                           "Havnegade 12, 6700 Esbjerg (lager og kontor, 1.850 m²)", *year,
                           D("38450.00"), pct("38450.00", "1.1")),
                PolicyLine("contents", "Løsøreforsikring", "40-118-0234",
                           "Driftsinventar og varelager, Havnegade 12", *year,
                           D("12980.00"), pct("12980.00", "1.1")),
                PolicyLine("motor", "Motorkøretøj, varebil", "51-220-7781",
                           "Ford Transit, reg. AB 12 345", *year, D("9640.00"), pct("9640.00", "4.2")),
                PolicyLine("motor", "Motorkøretøj, varebil", "51-220-7782",
                           "Mercedes Sprinter, reg. CD 67 890", *year, D("10215.00"), pct("10215.00", "4.2")),
                PolicyLine("motor", "Motorkøretøj, personbil", "51-220-7783",
                           "Toyota Corolla, reg. EF 24 680", *year, D("6380.00"), pct("6380.00", "4.2")),
                PolicyLine("liability", "Erhvervs- og produktansvar", "62-004-1129",
                           "Bygge- og anlægsvirksomhed, omsætning 48 mio. kr.", *year,
                           D("21700.00"), pct("21700.00", "1.1")),
                PolicyLine("workers_compensation", "Arbejdsskadeforsikring", "70-310-0045",
                           "42 ansatte, bygge og anlæg", *year, D("31920.00"), D("0.00")),
                PolicyLine("discount", "Samlerabat 5 % (bygning og løsøre)", None, None, None, None,
                           D("-2571.50"), pct("-2571.50", "1.1")),
                PolicyLine("fee", "Opkrævningsgebyr", None, None, None, None, D("45.00"), D("0.00")),
            ],
            labels=InsuranceLabels(
                "PRÆMIEOPKRÆVNING", "Forsikringstager", "Opkrævningsnr.", "Dato", "Betalingsdato",
                "Kundenr.", "Forsikringsmægler", "Police", "Dækning / forsikret", "Periode",
                "Præmie", "Afgift", "Beløb", "Præmie i alt", "Afgifter i alt", "I alt at betale DKK",
                "Betaling"),
            payment_account="Reg.nr. 5301 Kontonr. 0244 118 734",
            payment_reference="+71<000002026118734+85412270<",
            payment_lines=["Betales senest på betalingsdatoen. Ved for sen betaling bortfalder dækningen efter",
                           "forsikringsaftalelovens regler. Opkrævningen sendes også til din forsikringsmægler."],
            notes=["Afgift: skadesforsikringsafgift (bygning, løsøre, ansvar) og afgift på motorforsikring.",
                   "Arbejdsskadeforsikringen er afgiftsfri. Samlerabatten gives på bygning og løsøre."],
            fmt_money=money_dot,
            fmt_date=d_dash,
        ),
        InsuranceInvoiceSpec(
            folder="lansforsakringar",
            filename="premieavi_4410-2026-883.pdf",
            color=(0.42, 0.22, 0.52),
            insurer=["Länsförsäkringar AB", "Kungsgatan 44", "111 35 Stockholm", "Sverige"],
            footer=["Länsförsäkringar AB", "Org.nr 516406-9921", "Kungsgatan 44, 111 35 Stockholm",
                    "foretag@lansforsakringar.example", "Bankgiro 5050-1188"],
            policyholder=["Lindqvist Logistik AB", "Hamnvägen 7", "417 64 Göteborg", "Sverige"],
            customer_no="7731-0092",
            broker="Nordvind Assurance Partners AB",
            number="4410-2026-883",
            issued=date(2026, 11, 20),
            due=date(2026, 12, 31),
            currency="SEK",
            lines=[
                PolicyLine("building", "Fastighetsförsäkring", "FAS-339201",
                           "Terminalbyggnad, Hamnvägen 7, Göteborg", *year, D("64300.00"), D("0.00")),
                PolicyLine("motor", "Fordonsförsäkring, lastbil", "FOR-118450",
                           "Volvo FH 500, ABC 123", *year, D("28750.00"), D("3190.00")),
                PolicyLine("motor", "Fordonsförsäkring, lastbil", "FOR-118451",
                           "Scania R 450, DEF 456", *year, D("27980.00"), D("3104.00")),
                PolicyLine("motor", "Fordonsförsäkring, personbil", "FOR-118452",
                           "Volvo XC60, GHI 789", *year, D("8420.00"), D("1056.00")),
                PolicyLine("cargo", "Transportförsäkring, gods", "TRA-002214",
                           "Varor under transport, max 2 MSEK per transport", *year, D("19600.00"), D("0.00")),
                PolicyLine("liability", "Verksamhets- och produktansvar", "ANS-774410",
                           "Logistik och lagerhållning", *year, D("14250.00"), D("0.00")),
                PolicyLine("business_interruption", "Avbrottsförsäkring", "AVB-339201",
                           "Terminaldrift, ansvarstid 12 månader", *year, D("11900.00"), D("0.00")),
                PolicyLine("discount", "Flerårsrabatt 3 %", None, None, None, None, D("-4750.00"), D("0.00")),
                PolicyLine("fee", "Aviavgift", None, None, None, None, D("39.00"), D("0.00")),
            ],
            labels=InsuranceLabels(
                "PREMIEAVI", "Försäkringstagare", "Avinummer", "Datum", "Förfallodag",
                "Kundnummer", "Försäkringsmäklare", "Försäkring", "Omfattning / försäkrat", "Period",
                "Premie", "Skatt", "Belopp", "Premie totalt", "Skatt totalt", "Att betala SEK",
                "Betalning"),
            payment_account="Bankgiro 5050-1188",
            payment_reference="44102026883017",
            reference_label="OCR ",
            payment_lines=["Betala senast på förfallodagen. Ange OCR-numret vid betalning.",
                           "Kopia av premieavin har skickats till er försäkringsmäklare."],
            notes=["Skatt: skatt på trafikförsäkringspremie (32 % av trafikdelen) för fordonen.",
                   "Övriga försäkringar är skattefria. Flerårsrabatten gäller avtal t.o.m. 2029."],
            fmt_money=money_space,
            fmt_date=d_iso,
        ),
        InsuranceInvoiceSpec(
            folder="aviva_insurance",
            filename="premium_invoice_TM-INV-2026-55871.pdf",
            color=(0.55, 0.12, 0.18),
            insurer=["Aviva Insurance Limited", "88 Fenwick Street", "London EC3M 5DD", "United Kingdom"],
            footer=["Aviva Insurance Limited", "Registered in England No. 09441872",
                    "88 Fenwick Street, London EC3M 5DD", "commercial@aviva.example"],
            policyholder=["Ashcombe Hotels Ltd", "Finance Department", "The Old Maltings", "Bath BA1 2QF"],
            customer_no="AH-20417",
            broker="Nordvind Assurance Partners Ltd",
            number="TM-INV-2026-55871",
            issued=date(2026, 12, 3),
            due=date(2027, 1, 17),
            currency="GBP",
            lines=[
                PolicyLine("building", "Property: Buildings", "PRP-55871-01",
                           "The Old Maltings Hotel, Bath BA1 2QF", *year, D("18400.00"), pct("18400.00", "12")),
                PolicyLine("building", "Property: Buildings", "PRP-55871-02",
                           "Ashcombe Lodge, Wells BA5 1TB", *year, D("9850.00"), pct("9850.00", "12")),
                PolicyLine("contents", "Contents and Stock", "PRP-55871-03",
                           "Both sites: furniture, linen, bar stock", *year, D("6120.00"), pct("6120.00", "12")),
                PolicyLine("business_interruption", "Business Interruption", "BIN-55871-04",
                           "Gross profit, 24-month indemnity period", *year, D("7300.00"), pct("7300.00", "12")),
                PolicyLine("liability", "Employers' and Public Liability", "LIA-55871-05",
                           "EL 10m / PL 5m, 64 employees", *year, D("5980.00"), pct("5980.00", "12")),
                PolicyLine("motor", "Motor Fleet", "MOT-55871-06",
                           "3 vehicles: minibus and 2 vans", *year, D("8640.00"), pct("8640.00", "12")),
                PolicyLine("cyber", "Cyber Liability", "CYB-55871-07",
                           "Booking systems and guest data, limit 1m", *year, D("2450.00"), pct("2450.00", "12")),
                PolicyLine("discount", "Mid-term adjustment: van removed", "MOT-55871-06",
                           "Ford Transit Custom, KX71 HBN", date(2027, 3, 1), date(2027, 12, 31),
                           D("-720.00"), pct("-720.00", "12")),
                PolicyLine("fee", "Policy administration fee", None, None, None, None, D("75.00"), D("0.00")),
            ],
            labels=InsuranceLabels(
                "PREMIUM INVOICE", "Policyholder", "Invoice No.", "Invoice Date", "Payment Date",
                "Client Ref.", "Broker", "Policy", "Cover / insured", "Period",
                "Premium", "IPT", "Amount", "Total premium", "Total IPT (12%)", "Total payable GBP",
                "Payment"),
            payment_account="Sort code 30-94-57, account 61004418",
            payment_reference="TM55871AH",
            payment_lines=["Please pay by the payment date quoting the reference above.",
                           "Cover may be cancelled if payment is not received. A copy has been sent to your broker."],
            notes=["IPT: Insurance Premium Tax at 12%. The administration fee is not subject to IPT.",
                   "The mid-term adjustment credits the premium for the van removed from 1 March 2027."],
            fmt_money=money_en,
            fmt_date=d_short,
        ),
    ]


# ---------------------------------------------------------------- drawing

def _fit(text: str, width: float, size: float, bold: bool = False, smallest: float = 5.5) -> float:
    """The largest font size up to `size` at which `text` fits in `width`."""
    while _width(text, size, bold) > width and size > smallest:
        size -= 0.25
    return size


def render(spec: InsuranceInvoiceSpec, path: Path, style: InvoicePageStyle | None = None) -> Path:
    style = style or InvoicePageStyle()
    lab = spec.labels
    c = spec.color
    light = tuple(1 - (1 - v) * 0.1 for v in c)
    money = spec.fmt_money
    white = (1, 1, 1)

    doc = pymupdf.open()
    page = doc.new_page(width=style.width, height=style.height)

    # Accent bar, logo, insurer, title
    page.draw_rect(pymupdf.Rect(0, 0, style.width, 8), color=None, fill=c, width=0)
    page.draw_rect(pymupdf.Rect(style.left, 32, style.left + 40, 72), color=None, fill=c, width=0, radius=0.18)
    initials = "".join(w[0] for w in spec.insurer[0].split()[:2]).upper()
    _text(page, style, style.left + 20 - _width(initials, 15, True) / 2, 57, initials, 15, True, white)
    _text(page, style, style.left + 52, 46, spec.insurer[0], 14, True)
    for i, line in enumerate(spec.insurer[1:]):
        _text(page, style, style.left + 52, 59 + i * 10, line, 8, color=style.grey)
    _text(page, style, style.right, 56, lab.title, _fit(lab.title, 220, 20, True), True, c, align="right")

    # Policyholder (left) and invoice facts (right)
    y0 = 122
    _text(page, style, style.left, y0, lab.policyholder.upper(), 7, True, style.grey)
    for i, line in enumerate(spec.policyholder):
        _text(page, style, style.left, y0 + 14 + i * 12, line, 9, bold=(i == 0))
    meta = [
        (lab.number, spec.number),
        (lab.issued, spec.fmt_date(spec.issued)),
        (lab.due, spec.fmt_date(spec.due)),
        (lab.customer_no, spec.customer_no),
        (lab.broker, spec.broker),
    ]
    page.draw_rect(pymupdf.Rect(300, y0 - 11, style.right, y0 + 69), color=None, fill=light, width=0)
    for i, (k, v) in enumerate(meta):
        y = y0 + 3 + i * 14
        _text(page, style, 308, y, k, 8, color=style.grey)
        _text(page, style, style.right - 8, y, v, _fit(v, 150, 8.5, i < 3), bold=(i < 3), align="right")

    # Policy table: policy | cover and insured object | period | premium | tax | amount
    ty = 228
    col = {"policy": style.left + 6, "cover": 128, "period": 318, "premium": 432, "tax": 482, "amount": style.right - 6}
    page.draw_rect(pymupdf.Rect(style.left, ty - 12, style.right, ty + 6), color=None, fill=c, width=0)
    _text(page, style, col["policy"], ty, lab.policy, 7.5, True, white)
    _text(page, style, col["cover"], ty, lab.cover, 7.5, True, white)
    _text(page, style, col["period"], ty, lab.period, 7.5, True, white)
    for key in ("premium", "tax", "amount"):
        _text(page, style, col[key], ty, getattr(lab, key), 7.5, True, white, "right")

    y = ty + 22
    for n, line in enumerate(spec.lines):
        if n % 2 == 1:
            page.draw_rect(pymupdf.Rect(style.left, y - 11, style.right, y + 17), color=None, fill=light, width=0)
        _text(page, style, col["policy"], y, line.policy_number or "", _fit(line.policy_number or "", 70, 8))
        _text(page, style, col["cover"], y, line.description, _fit(line.description, 185, 8.5, True), True)
        if line.insured_object:
            _text(page, style, col["cover"], y + 11, line.insured_object,
                  _fit(line.insured_object, 185, 7.5), color=style.grey)
        if line.start and line.end:
            _text(page, style, col["period"], y, spec.fmt_date(line.start), 7.5)
            _text(page, style, col["period"], y + 11, "- " + spec.fmt_date(line.end), 7.5, color=style.grey)
        _text(page, style, col["premium"], y, money(line.premium), 8.5, align="right")
        _text(page, style, col["tax"], y, money(line.tax), 8.5, align="right")
        _text(page, style, col["amount"], y, money(line.amount), 8.5, True, align="right")
        y += 30
    page.draw_line((style.left, y - 12), (style.right, y - 12), color=style.rule, width=0.6)

    # Totals
    y += 6
    for label, value in ((lab.premium_total, spec.premium_total), (lab.tax_total, spec.tax_total)):
        _text(page, style, 330, y, label, 9, color=style.grey)
        _text(page, style, col["amount"], y, money(value), 9, align="right")
        y += 15
    page.draw_rect(pymupdf.Rect(320, y - 4, style.right, y + 20), color=None, fill=c, width=0)
    _text(page, style, 330, y + 12, lab.total, 10.5, True, white)
    _text(page, style, col["amount"], y + 12, money(spec.total), 10.5, True, white, "right")

    # Payment and notes
    y += 48
    _text(page, style, style.left, y, lab.payment.upper(), 7, True, style.grey)
    payment = [f"{lab.due}: {spec.fmt_date(spec.due)}", spec.payment_account,
               spec.reference_label + spec.payment_reference,
               *spec.payment_lines]
    for i, line in enumerate(payment):
        _text(page, style, style.left, y + 14 + i * 12, line, _fit(line, style.right - style.left, 8.5),
              bold=(i < 3))
    y += 14 + len(payment) * 12 + 8
    for i, line in enumerate(spec.notes):
        _text(page, style, style.left, y + i * 11, line, _fit(line, style.right - style.left, 7.5), color=style.grey)

    # Footer
    page.draw_line((style.left, 790), (style.right, 790), color=style.rule, width=0.6)
    footer = "  |  ".join(spec.footer)
    _text(page, style, style.left, 805, footer, _fit(footer, style.right - style.left, 7), color=style.grey)

    doc.set_metadata({
        "title": f"{lab.title.title()} {spec.number}",
        "author": spec.insurer[0],
        "creator": "Premium invoicing",
        "producer": "Premium invoicing",
        "creationDate": pymupdf.get_pdf_now(),
    })
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(path, garbage=4, deflate=True)
    doc.close()
    return path


def make_insurance(data_dir: Path, specs: list[InsuranceInvoiceSpec] | None = None,
                   style: InvoicePageStyle | None = None, json_only: bool = False) -> list[Path]:
    """The insurance premium invoices plus their answer files. ``json_only``: write only
    the answer files (keeps existing PDFs, and so their cache keys)."""
    specs = insurance_specs() if specs is None else specs
    written = []
    for s in specs:
        pdf = data_dir / s.folder / s.filename
        if not json_only:
            written.append(render(s, pdf, style))
        written.append(write_expected(pdf, s.expected()))
    return written


def last_year_premiums(specs: list[InsuranceInvoiceSpec] | None = None) -> list[dict]:
    """Last year's (2026) premium for every policy on the sample invoices, for the premium
    index check (invoices/premiums.py). Most rose within their insurer's index range (green);
    one of Länsförsäkringar's trucks rose 12 % (red), so that invoice shows a red lamp.
    Länsförsäkringar also billed a third truck last year that is not on this year's invoice,
    so the check of policies missing since last year has one to show."""
    increase_pct = {"Tryg": Decimal("4.5"), "Länsförsäkringar": Decimal("4.0"), "Aviva": Decimal("3.5")}
    outliers = {"FOR-118450": Decimal("12.0")}  # Volvo FH 500: well above the index
    rows = []
    for spec in specs or insurance_specs():
        insurer = spec.insurer[0].split(" ")[0]  # "Tryg Forsikring A/S" -> "Tryg"
        for line in spec.lines:
            if not line.policy_number or line.cover in ("discount", "fee", "item"):
                continue
            rise = outliers.get(line.policy_number, increase_pct[insurer])
            rows.append({
                "insurer": insurer,
                "policy_number": line.policy_number,
                "year": 2026,
                "premium": float(_cents(line.premium / (1 + rise / 100))),
                "currency": spec.currency,
                "policyholder": spec.policyholder[0],
                "description": f"{line.description}: {line.insured_object}" if line.insured_object else line.description,
            })
    rows.append({"insurer": "Länsförsäkringar", "policy_number": "FOR-118453", "year": 2026, "premium": 24310.0,
                 "currency": "SEK", "policyholder": "Lindqvist Logistik AB",
                 "description": "Fordonsförsäkring, lastbil: Volvo FL, JKL 012"})
    return rows
