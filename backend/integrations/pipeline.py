"""Reading one PDF with the pipeline API (POST /invoices), and the one line of
text Horizon shows on the card. How the PDF is read (parser, models, prompts) is
set in hyperparams.py, which the pipeline API uses."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable
from urllib.parse import quote

from service.settings import RunServiceSettings


class ReadFailed(Exception):
    """The pipeline refused the file or answered nonsense. Shown to employees."""


class PipelineDown(ReadFailed):
    """The pipeline could not be reached (e.g. still starting): the run waits and is tried again."""


# (pdf bytes, file name) -> the pipeline's answer (InvoiceResponse); raises ReadFailed
Read = Callable[[bytes, str], dict[str, Any]]


@dataclass(frozen=True)
class PipelineClient:
    settings: RunServiceSettings

    def __call__(self, pdf: bytes, file_name: str) -> dict[str, Any]:
        request = urllib.request.Request(
            f"{self.settings.pipeline_url.rstrip('/')}/invoices",
            data=pdf,
            method="POST",
            headers={"Content-Type": "application/pdf", "X-Filename": quote(file_name)},
        )
        try:
            with urllib.request.urlopen(request, timeout=self.settings.pipeline_timeout) as response:
                body = response.read()
        except urllib.error.HTTPError as e:
            raise ReadFailed(f"the pipeline refused the file ({_detail(e.read()) or f'HTTP {e.code}'})") from e
        except TimeoutError as e:  # reached, but no answer in time: retrying could cost again
            raise ReadFailed(f"the pipeline did not answer within {self.settings.pipeline_timeout:g} seconds") from e
        except (urllib.error.URLError, OSError) as e:
            if isinstance(getattr(e, "reason", None), TimeoutError):
                raise ReadFailed(f"the pipeline did not answer within {self.settings.pipeline_timeout:g} seconds") from e
            raise PipelineDown("the pipeline could not be reached") from e
        try:
            answer = json.loads(body)
        except ValueError as e:
            raise ReadFailed("the pipeline did not answer with JSON") from e
        if not isinstance(answer, dict) or "invoice" not in answer:
            raise ReadFailed("the pipeline did not return an invoice")
        return answer


def _detail(body: bytes) -> str | None:
    try:
        detail = json.loads(body).get("detail")
    except (ValueError, AttributeError):
        return None
    return detail if isinstance(detail, str) else None


def failed_line(reason: str) -> str:
    return f"Could not read the PDF: {reason.rstrip('.')}. Needs a manual check."


def result_line(answer: dict[str, Any]) -> tuple[str, str | None]:
    """(the one line for Horizon's card, the error if the pipeline could not read it)."""
    problems = [p for p in answer.get("problems") or [] if isinstance(p, str)]
    if answer.get("status") == "failed":
        error = problems[0] if problems else "the pipeline could not read it"
        return failed_line(error), error
    values = (answer.get("invoice") or {}).get("values") or {}
    total, currency, due = values.get("total"), values.get("currency"), values.get("due_date")
    amount = f"{currency + ' ' if currency else ''}{total:,.2f}" if isinstance(total, (int, float)) else "Total unknown"
    line = f"{amount}{f', due {due}' if due else ''}."
    if problems or answer.get("status") != "ok":
        shown = "; ".join(problems[:2]) + ("; …" if len(problems) > 2 else "") or "Some values could not be read"
        return f"{line} {shown.rstrip('.')}. Needs a manual check.", None
    return f"{line} Ready to approve.", None


def structured_result(answer: dict[str, Any] | None, summary: str, error: str | None) -> dict[str, Any]:
    """What a read found, as JSON (the result columns in HIRO's database):
    summary   the one line on Horizon's card
    outcome   ok | partial | failed
    values    the invoice's values (invoice_date, due_date, currency, net, vat, total, ...)
    problems  what the pipeline could not read or check
    error     why the read failed, if it did"""
    a = answer or {}
    return {
        "summary": summary,
        "outcome": "failed" if error else a.get("status"),
        "values": (a.get("invoice") or {}).get("values") or {},
        "problems": [p for p in a.get("problems") or [] if isinstance(p, str)],
        "error": error,
    }
