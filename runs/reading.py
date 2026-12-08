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

from .settings import RunServiceSettings


class ReadFailed(Exception):
    """The pipeline could not be asked (not reachable, refused the file). Shown to employees."""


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
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise ReadFailed("the pipeline could not be reached") from e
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
