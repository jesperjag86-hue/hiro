"""Reports each run to Horizon's board (Horizon's API, /api/v1/tasks).

Horizon keeps only the card: status, one line of text and the link to the run's
page here. Every update is written to the outbox first and sent in order; if
Horizon is down the service keeps working and the updates are sent later.

    received   POST  {externalId, title, description, status: STAGED, mailTask}
    reading    PATCH {status: RUNNING}
    read       PATCH {status: READY, result, resultUrl}
    stored     PATCH {status: DONE}
"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Callable
from urllib.parse import quote

from service.settings import RunServiceSettings
from database import Run, RunStore


@dataclass(frozen=True)
class HttpAnswer:
    status: int
    body: str


# (method, url, json body, api key) -> answer; replaced in tests
Send = Callable[[str, str, dict[str, Any], str], HttpAnswer]


def urllib_send(method: str, url: str, body: dict[str, Any], api_key: str) -> HttpAnswer:
    request = urllib.request.Request(
        url,
        data=None if method == "GET" else json.dumps(body).encode(),
        method=method,
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return HttpAnswer(response.status, response.read().decode())
    except urllib.error.HTTPError as e:
        return HttpAnswer(e.code, e.read().decode(errors="replace"))


def describe(source: dict[str, Any] | None) -> str:
    """'Received by mail from Nordlys <billing@nordlys.test>: "Invoice 4471".'"""
    if not source:
        return ""
    subject = source.get("subject")
    return f"Received by mail from {source.get('from') or 'an unknown sender'}" + (
        f': "{subject}".' if subject else "."
    )


class Horizon:
    def __init__(self, store: RunStore, settings: RunServiceSettings, send: Send = urllib_send):
        self.store = store
        self.settings = settings
        self.send = send
        self.log = logging.getLogger("hiro.runs.horizon")

    def _queue(self, method: str, path: str, body: dict[str, Any]) -> None:
        if self.settings.horizon_configured:  # standalone (no Horizon): nothing to report
            self.store.enqueue(method, path, body)

    @staticmethod
    def _task(run: Run) -> str:
        return f"/api/v1/tasks/{quote(run.id, safe='')}"

    # ---- the updates ----
    def received(self, run: Run) -> None:
        body: dict[str, Any] = {
            "externalId": run.id,
            "title": run.title,
            "description": " ".join(
                filter(None, ["Read the invoice's dates and amounts with the hiro pipeline.", describe(run.source)])
            ),
            "status": "STAGED",
        }
        if run.mail_id:
            body["mailTask"] = f"mail-{run.mail_id}"  # the mail's card on the board becomes this run's card
        self._queue("POST", "/api/v1/tasks", body)

    def reading(self, run: Run) -> None:
        self._queue("PATCH", self._task(run), {"status": "RUNNING"})

    def read(self, run: Run, summary: str) -> None:
        self._queue("PATCH", self._task(run), {"status": "READY", "result": summary, "resultUrl": self.settings.run_url(run.id)})

    def stored(self, run: Run, by: str | None = None) -> None:
        self._queue("PATCH", self._task(run), {"status": "DONE", **({"completedBy": by} if by else {})})

    # ---- sending ----
    def flush(self, now: datetime | None = None) -> None:
        """Sends the waiting updates in order. Stops at the first one that must wait,
        so an update is never sent before the one that creates the card."""
        if not self.settings.horizon_configured:
            return
        now = now or datetime.now(UTC)
        for row in self.store.pending():
            if row["next_attempt_at"] and datetime.fromisoformat(row["next_attempt_at"]) > now:
                return
            attempts = row["attempts"] + 1
            body = row["body"]
            url = f"{self.settings.horizon_url.rstrip('/')}{row['path']}"
            try:
                answer = self.send(row["method"], url, body, self.settings.horizon_api_key)
            except Exception as e:  # network error, timeout, Horizon down
                self._retry_later(row, attempts, f"{type(e).__name__}: {e}", now)
                return
            if 200 <= answer.status < 300 or (answer.status == 409 and body.get("status") == "DONE"):
                self.store.outbox_result(row["n"], "sent", attempts, None, None)  # 409 on DONE: already completed
                self._remember_card(answer)
            elif answer.status in (401, 408, 429) or answer.status >= 500:
                self._retry_later(row, attempts, f"HTTP {answer.status}: {answer.body[:300]}", now)
                return
            else:  # 400, 404, other 409: the same update can never succeed
                self.log.error("Horizon refused %s %s: HTTP %s %s", row["method"], row["path"], answer.status, answer.body[:300])
                self.store.outbox_result(row["n"], "failed", attempts, f"HTTP {answer.status}: {answer.body[:300]}", None)

    def _remember_card(self, answer: HttpAnswer) -> None:
        """Horizon answers with the card: keep its number (#by6f) with the run."""
        try:
            card = json.loads(answer.body or "{}")
        except ValueError:
            return
        if isinstance(card, dict) and card.get("externalId") and card.get("shortId"):
            self.store.set_task_short_id(card["externalId"], card["shortId"])

    def fill_in_card_numbers(self) -> int:
        """Asks Horizon for the card number of each run that has none yet (runs made
        before HIRO stored it). Best effort: Horizon down or the card gone, it stays empty."""
        if not self.settings.horizon_configured:
            return 0
        found = 0
        for run_id in self.store.without_task_short_id():
            url = f"{self.settings.horizon_url.rstrip('/')}/api/v1/tasks/{quote(run_id, safe='')}"
            try:
                answer = self.send("GET", url, {}, self.settings.horizon_api_key)
            except Exception:
                return found  # Horizon is not reachable now; try at the next start
            if answer.status == 200:
                self._remember_card(answer)
                found += 1
        return found

    def _retry_later(self, row: Any, attempts: int, error: str, now: datetime) -> None:
        waits = self.settings.retry_seconds
        wait = waits[min(attempts - 1, len(waits) - 1)]
        self.log.warning("Horizon update %s %s failed (%s); retrying in %ss", row["method"], row["path"], error, wait)
        self.store.outbox_result(
            row["n"], "pending", attempts, error, (now + timedelta(seconds=wait)).isoformat(timespec="seconds")
        )
