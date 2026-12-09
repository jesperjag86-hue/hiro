"""Hyperparameters: one frozen class per node; the defaults are the values used.

Parsing: LlamaParse (LLAMA_CLOUD_API_KEY in .env). Dates, amounts and lines: Groq
(GROQ_API_KEY in .env; a free key from https://console.groq.com/keys, no card). Groq
keeps no inputs or outputs by default (its "Your data" page); check its terms before
sending real invoices, and set Zero Data Retention in its Data Controls. A step can
use Gemini (GEMINI_API_KEY) or Claude instead: set its provider and model.
"""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class ParseParams:
    engine: str = "llamaparse"  # "llamaparse" (LlamaCloud, key in .env) or "pymupdf" (local)
    ocr: bool = True
    result_type: str | None = "markdown"  # llamaparse: "markdown" or "text"
    # llamaparse tier, credits per page: "fast" 1 (no AI model, text-layer PDFs),
    # "cost_effective" 3, "agentic" 10, "agentic_plus" 25. Credit = $0.0015 (pay as you go).
    tier: str | None = "fast"
    tier_version: str | None = "latest"  # pin a dated version (e.g. "2026-01-08") for stable results
    language: str | None = None  # llamaparse: e.g. "en", "da"; None = LlamaParse default


@dataclass(frozen=True)
class DateParams:
    provider: str = "groq"  # "groq", "gemini" or "anthropic" (Claude); API keys in .env
    model: str = "openai/gpt-oss-20b"  # Groq free tier: 30 RPM, 8K tokens/min, 1K per day
    system_prompt: str = """\
You extract dates from the text of one invoice.

Return:
- invoice_date: the date the invoice was issued.
- due_date: the date payment is due. If only payment terms are given (for example "net 30"), compute it from the invoice date.

Write dates as YYYY-MM-DD. Numeric dates on these invoices are day-first (DD-MM-YYYY, DD.MM.YYYY, DD/MM/YYYY) unless the year comes first. Use null for a date the invoice does not state or imply; never guess.
"""
    prompt: str = "<invoice>\n{text}\n</invoice>"  # {text} = the parsed invoice text


@dataclass(frozen=True)
class AmountParams:
    provider: str = "groq"  # "groq", "gemini" or "anthropic" (Claude); API keys in .env
    model: str = "openai/gpt-oss-20b"  # Groq free tier: 30 RPM, 8K tokens/min, 1K per day
    system_prompt: str = """\
You extract the money amounts from the text of one invoice.

Return:
- currency: the ISO 4217 code the invoice is billed in (for example DKK, SEK, EUR). "kr." on a Danish invoice is DKK. Use null if no currency is stated.
- net: the amount before VAT (subtotal). On an insurance premium invoice: the total premium before taxes.
- vat: the VAT amount (moms / mva), not the rate. On an insurance premium invoice, which has no VAT: the total of the insurance taxes and levies (for example IPT, skadesforsikringsafgift, skatt på trafikförsäkringspremie).
- total: the total including VAT, the amount to pay.

Write amounts as plain numbers with a dot as decimal separator (1.234,56 becomes 1234.56). Ignore VAT numbers, company registration numbers and bank details. Use null for an amount the invoice does not state; never guess.
"""
    prompt: str = "<invoice>\n{text}\n</invoice>"  # {text} = the parsed invoice text
    currency_default: str = "DKK"


@dataclass(frozen=True)
class LineParams:
    provider: str = "groq"  # "groq", "gemini" or "anthropic" (Claude); API keys in .env
    # The hardest step (one entry per line): the larger model, with its own free-tier limits
    model: str = "openai/gpt-oss-120b"  # Groq free tier: 30 RPM, 8K tokens/min, 1K per day
    system_prompt: str = """\
You read one invoice for an insurance broker, usually an insurer's premium invoice to a business client with one line per policy.

Return:
- issuer: who sent the invoice (the insurer); customer: who is billed (the policyholder).
- invoice_number; payment_reference: what to quote when paying (OCR, FIK, payment reference); payment_account: where to pay (bank account, Bankgiro, IBAN, sort code and account).
- lines: every line of the invoice, in order, including discounts, credits, adjustments and fees. For each line:
  - cover: the kind of cover in English, whatever the invoice's language: building (bygning, fastighet, property buildings), contents (løsøre, inventarie, contents and stock), motor (motorkøretøj, fordon, motor fleet, car, van, truck), liability (ansvar, employers' or public liability), business_interruption (driftstab, avbrott), cargo (transport, gods), workers_compensation (arbejdsskade), cyber, travel, health, other_insurance; fee for fees and charges; discount for discounts, rebates, credits and mid-term adjustments; item for a line that is not insurance.
  - description: the kind of cover only, as printed; insured_object: what is insured, word for word and complete (address, vehicle and registration, staff, activity); policy_number. In the text the two often run together on one line: "Motorkøretøj, lastbil Iveco Daily, reg. XY 98 765" is description "Motorkøretøj, lastbil" and insured_object "Iveco Daily, reg. XY 98 765"; "Property: Buildings 12 High Street, York YO1 7HH" is "Property: Buildings" and "12 High Street, York YO1 7HH". A fee or discount line usually has no insured object.
  - period_start and period_end of the cover, YYYY-MM-DD.
  - premium: the amount before tax; tax: the tax on this line as printed (0 if printed as 0); amount: the line's total as printed. Credits and discounts are negative.
- tax_below_lines: VAT or tax added below the lines that is NOT already included in the line amounts; null when the lines already include their tax (a "total tax" row that only sums the lines' tax is not added below).
- total: the total to pay, as printed.

Write dates as YYYY-MM-DD (numeric dates are day-first unless the year comes first) and amounts as plain numbers with a dot as decimal separator (1.234,56 becomes 1234.56; 12 500,00 becomes 12500.00). Copy amounts as printed; do not calculate or correct them. Use null for anything the invoice does not state; never guess.
"""
    prompt: str = "<invoice>\n{text}\n</invoice>"  # {text} = the parsed invoice text


@dataclass(frozen=True)
class CheckParams:
    tolerance: float = 0.01  # amounts this close are equal (rounding to cents)


@dataclass(frozen=True)
class RunSettings:
    max_concurrency: int = 8
    # Requests per minute per model, at or below your free-tier limits (Groq:
    # https://console.groq.com/settings/limits; Gemini: https://aistudio.google.com/rate-limit).
    # One call per PDF per LLM step. On Groq's free tier the 8K tokens/minute binds first:
    # one call is about 2K tokens (the dates and amounts steps) or 4K (the lines step).
    llm_requests_per_minute: dict[str, float] = field(default_factory=lambda: {
        "openai/gpt-oss-20b": 4,  # the dates and amounts steps share it: 2 invoices a minute
        "openai/gpt-oss-120b": 2,
        "gemma-4-31b-it": 10,  # 30 RPM, but its 16K tokens/min binds first (~1.5K tokens per invoice)
        "gemini-3.5-flash-lite": 15,
        "gemini-3.1-flash-lite": 15,
    })
    llm_default_requests_per_minute: float = 10.0  # models not listed above
    llm_retries: int = 5  # retries with growing waits on 429 "too many requests" / server errors


@dataclass(frozen=True)
class PipelineConfig:
    parse: ParseParams = field(default_factory=ParseParams)
    dates: DateParams = field(default_factory=DateParams)
    amounts: AmountParams = field(default_factory=AmountParams)
    lines: LineParams = field(default_factory=LineParams)
    check: CheckParams = field(default_factory=CheckParams)
    run: RunSettings = field(default_factory=RunSettings)
