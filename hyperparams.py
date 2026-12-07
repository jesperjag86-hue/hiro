"""Hyperparameters: one frozen class per node; the defaults are the values used.

Parsing: LlamaParse (LLAMA_CLOUD_API_KEY in .env). Dates and amounts: Gemini
(GEMINI_API_KEY in .env). With a key from a Google project without billing this
runs on Gemini's free tier. Free-tier prompts and responses may be used by Google
to improve its products and read by human reviewers; Google says not to send
confidential or personal data there, and to use the paid tier for services
offered to users in the EEA, Switzerland or the UK. Use a paid key for real invoices.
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
    method: str = "llm"  # "llm" or "rules"
    provider: str | None = "gemini"  # "gemini" or "anthropic" (Claude); API keys in .env
    # Gemma 4 31B: free tier 30 RPM / 14,400 per day. Check the exact ID with
    # `uv run python -m scripts.list_gemini_models`.
    model: str | None = "gemma-4-31b-it"
    system_prompt: str | None = """\
You extract dates from the text of one invoice.

Return:
- invoice_date: the date the invoice was issued.
- due_date: the date payment is due. If only payment terms are given (for example "net 30"), compute it from the invoice date.

Write dates as YYYY-MM-DD. Numeric dates on these invoices are day-first (DD-MM-YYYY, DD.MM.YYYY, DD/MM/YYYY) unless the year comes first. Use null for a date the invoice does not state or imply; never guess.
"""
    prompt: str | None = "<invoice>\n{text}\n</invoice>"  # {text} = the parsed invoice text


@dataclass(frozen=True)
class AmountParams:
    method: str = "llm"  # "llm" or "rules"
    provider: str | None = "gemini"  # "gemini" or "anthropic" (Claude); API keys in .env
    model: str | None = "gemini-3.5-flash-lite"  # free tier 15 RPM / 500 per day
    system_prompt: str | None = """\
You extract the money amounts from the text of one invoice.

Return:
- currency: the ISO 4217 code the invoice is billed in (for example DKK, SEK, EUR). "kr." on a Danish invoice is DKK. Use null if no currency is stated.
- net: the amount before VAT (subtotal).
- vat: the VAT amount (moms / mva), not the rate.
- total: the total including VAT, the amount to pay.

Write amounts as plain numbers with a dot as decimal separator (1.234,56 becomes 1234.56). Ignore VAT numbers, company registration numbers and bank details. Use null for an amount the invoice does not state; never guess.
"""
    prompt: str | None = "<invoice>\n{text}\n</invoice>"  # {text} = the parsed invoice text
    currency_default: str = "DKK"


@dataclass(frozen=True)
class RunSettings:
    max_concurrency: int = 8
    # Requests per minute per model, at or below your free-tier limits
    # (https://aistudio.google.com/rate-limit). One call per PDF per LLM step.
    llm_requests_per_minute: dict[str, float] = field(default_factory=lambda: {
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
    run: RunSettings = field(default_factory=RunSettings)
