"""The run service's HTTP API.

For the web page (through its nginx, at /api/...; no login):
    GET  /api/info                      the app name and Horizon's address (for "← Horizon")
    GET  /api/runs[?mail=<mail id>|?pdf=<SHA-256>]   the latest runs; from one mail; of one PDF
    GET  /api/runs/<id>                 one run (what a card on Horizon's board links to)
    GET  /api/runs/<id>/flow            its way through the system, for Horizon's "Show the flow"
    GET  /api/runs/<id>/pdf             its PDF
    POST /api/runs/<id>/store           the result is checked: Horizon moves the card to Completed;
                                        a premium invoice's premiums become next year's "last year"
    POST /api/runs/<id>/read-again      read the PDF again with the settings in hyperparams.py now
    POST /api/runs/<id>/corrections     correct values the pipeline misread (before storing)
    POST /api/runs/<id>/letter          the letter to the policyholder was sent (premiums outside the index)
    GET  /api/accuracy                  per field: how many stored runs needed a correction
    GET  /api/premiums                  the premium index: insurers' ranges, last year's premiums, changes
    PUT  /api/premiums/insurers/<name>  set an insurer's range (or add the insurer)
    PUT  /api/premiums/policies         add or change last year's premium for a policy
    DELETE /api/premiums/policies/<insurer>/<policy>/<year>
    GET  /api/rules                     the checks' rules: tax rates, commission rates, payment accounts
    PUT  /api/rules/tax, /api/rules/commission, PUT|DELETE /api/rules/accounts   change them (logged)
    GET  /api/runs/<id>/booking.csv     the booking file of one stored invoice (finance system)
    GET  /api/bookings.csv[?since=YYYY-MM-DD]   the booking file of every stored invoice
The page sends who did it as "by" (HIRO has no login: the name typed on the page).

For Horizon (container to container, not through the web page):
    POST /inbox                         the mail handler hands over PDF(s) with their mail note
    GET  /demo/status, POST /demo/pause|resume|reset   Horizon's demo controls (demo mode only)
    GET  /health
"""

from __future__ import annotations

import hmac
import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import Response

from service.flow import build_flow
from integrations.horizon import Horizon, Send, urllib_send
from service.multipart import parse_form
from integrations.pipeline import PipelineClient, Read
from service.settings import RunServiceSettings
from service.web import add_web
from invoices.premiums import PremiumIndexDefaults
from invoices.checks import RulesDefaults
from integrations.hippo import HippoClient, Lookup
from invoices.review import CorrectionError, Review
from database import RunStore
from integrations.documents import document_store
from service.worker import Worker


def create_service(
    settings: RunServiceSettings,
    *,
    read: Read | None = None,  # tests: a fake pipeline
    send: Send = urllib_send,  # tests: a fake Horizon
    start_worker: bool = True,
    hippo_lookup: Lookup | None = None,  # tests: a fake HIPPO
) -> FastAPI:
    log = logging.getLogger("hiro.runs")
    store = RunStore(settings.database(), documents=document_store(settings.documents_url),
                     migrate=settings.migrate_on_start)
    index = PremiumIndexDefaults()
    store.add_insurers(index.insurers, index.index_year)  # new insurers only: ranges set by hand are kept
    if settings.demo_mode:  # the sample premium invoices' policies, so the demo shows the check
        from dummy_data.insurance import last_year_premiums

        store.add_last_year_premiums(last_year_premiums())
    rules = RulesDefaults(due_warning_days=settings.due_warning_days)
    store.add_rules(rules)  # new rules only: rates and accounts set by hand are kept
    hippo = HippoClient(settings.hippo_url, settings.inbox_token) if settings.hippo_url and settings.inbox_token else None
    review = Review(store, index, rules, hippo=hippo_lookup or hippo)
    horizon = Horizon(store, settings, send)
    worker = Worker(settings, store, horizon, read or PipelineClient(settings), review)
    max_bytes = int(settings.max_pdf_mb * 1024 * 1024)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        log.info("HIRO runs: database %s, pipeline %s, Horizon %s",
                 store.engine.url.render_as_string(hide_password=True), settings.pipeline_url,
                 settings.horizon_url or "not configured")
        if start_worker:
            worker.start()
        yield
        if start_worker:
            worker.stop()

    api = FastAPI(title="HIRO runs", lifespan=lifespan)
    api.state.store, api.state.worker, api.state.horizon, api.state.review = store, worker, horizon, review

    def found(run_id: str):
        run = store.get(run_id)
        if not run:
            raise HTTPException(404, "HIRO has no run with this id")
        return run

    # ---- the web page ----
    @api.get("/api/info")
    def info() -> dict[str, Any]:
        return {"app": "HIRO", "horizon_url": settings.horizon_public_url or None}

    def who(body: dict[str, Any] | None, required: bool = True) -> str | None:
        name = str((body or {}).get("by") or "").strip()[:100] or None
        if required and not name:
            raise HTTPException(400, "Type your name at the top of the page first")
        return name

    # ---- the premium index (invoices/premiums.py) ----
    @api.get("/api/premiums")
    def premiums() -> dict[str, Any]:
        """The premium index the invoices are checked against, and its latest changes."""
        return {"index_year": index.index_year, "next_year": index.index_year + 1,
                "insurers": store.insurers(index.index_year),
                "last_year_premiums": store.last_year_premiums(index.index_year),
                "next_year_premiums": store.last_year_premiums(index.index_year + 1),
                "changes": store.premium_changes()}

    def percent(body: dict[str, Any], key: str) -> float:
        try:
            value = float(body[key])
        except (KeyError, TypeError, ValueError):
            raise HTTPException(400, f"{key} must be a number (percent)") from None
        if not -50 <= value <= 100:
            raise HTTPException(400, f"{key} must be between -50 and 100 percent")
        return round(value, 2)

    @api.put("/api/premiums/insurers/{name}")
    def set_insurer(name: str, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        by = who(body)
        low, high = percent(body, "increase_min_pct"), percent(body, "increase_max_pct")
        if low > high:
            raise HTTPException(400, "The lowest increase must not be above the highest")
        changes: dict[str, Any] = {"increase_min_pct": low, "increase_max_pct": high}
        if "country" in body:
            changes["country"] = str(body["country"] or "").strip() or None
        if "aliases" in body:
            changes["aliases"] = [str(a).strip() for a in body["aliases"] or [] if str(a).strip()]
        name = name.strip()
        if not name:
            raise HTTPException(400, "The insurer needs a name")
        store.set_insurer(name, index.index_year, changes, by)
        return premiums()

    @api.put("/api/premiums/policies")
    def set_policy(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        by = who(body)
        insurer, policy = str(body.get("insurer") or "").strip(), str(body.get("policy_number") or "").strip()
        if not insurer or not policy:
            raise HTTPException(400, "Insurer and policy number are needed")
        try:
            premium, year = round(float(body["premium"]), 2), int(body.get("year") or index.index_year)
        except (KeyError, TypeError, ValueError):
            raise HTTPException(400, "The premium must be a number") from None
        if premium <= 0:
            raise HTTPException(400, "The premium must be above 0")
        row = {"insurer": insurer, "policy_number": policy, "year": year, "premium": premium,
               **{k: (str(body[k]).strip() or None) for k in ("currency", "policyholder", "description")
                  if body.get(k) is not None}}
        store.set_premium(row, by)
        return premiums()

    @api.delete("/api/premiums/policies/{insurer}/{policy_number}/{year}")
    def delete_policy(insurer: str, policy_number: str, year: int, by: str = "") -> dict[str, Any]:
        name = who({"by": by})
        if not store.delete_premium(insurer, policy_number, year, name):
            raise HTTPException(404, "No such premium")
        return premiums()

    # ---- the rules of the checks (invoices/checks/) ----
    RULE_TABLES = ("tax_rules", "commission_rates", "payment_accounts")

    @api.get("/api/rules")
    def get_rules() -> dict[str, Any]:
        return {"tax_rules": store.tax_rules(), "commission_rates": store.commission_rates(),
                "payment_accounts": store.payment_accounts(), "changes": store.premium_changes(tables=RULE_TABLES)}

    def text_of(body: dict[str, Any], key: str) -> str:
        value = str(body.get(key) or "").strip()
        if not value:
            raise HTTPException(400, f"{key.replace('_', ' ')} is needed")
        return value[:200]

    @api.put("/api/rules/tax")
    def set_tax(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        by = who(body)
        rate = None if body.get("rate_pct") in (None, "") else percent(body, "rate_pct")
        store.set_tax_rule(text_of(body, "country"), text_of(body, "cover"), rate, by)
        return get_rules()

    @api.put("/api/rules/commission")
    def set_commission(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        by = who(body)
        store.set_commission_rate(text_of(body, "insurer"), text_of(body, "cover"), percent(body, "rate_pct"), by)
        return get_rules()

    @api.put("/api/rules/accounts")
    def add_account(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        by = who(body)
        store.add_payment_account(text_of(body, "insurer"), text_of(body, "account"), by)
        return get_rules()

    @api.delete("/api/rules/accounts")
    def delete_account(insurer: str, account: str, by: str = "") -> dict[str, Any]:
        name = who({"by": by})
        if not store.delete_payment_account(insurer, account, name):
            raise HTTPException(404, "No such account")
        return get_rules()

    # ---- booking files for the finance system ----
    def csv_response(content: str, name: str) -> Response:
        return Response("\ufeff" + content, media_type="text/csv; charset=utf-8",  # BOM: Excel reads UTF-8
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @api.get("/api/runs/{run_id}/booking.csv")
    def booking(run_id: str) -> Response:
        r = found(run_id)
        if r.status != "STORED" or r.error:
            raise HTTPException(409, "Only a stored invoice has a booking file")
        return csv_response(review.booking_csv([r]), f"booking_{r.id}.csv")

    @api.get("/api/bookings.csv")
    def bookings(since: str | None = None) -> Response:
        runs = [r for r in store.latest(limit=100000) if r.status == "STORED" and not r.error
                and (not since or (r.stored_at or "") >= since)]
        return csv_response(review.booking_csv(list(reversed(runs))), f"bookings{'_since_' + since if since else ''}.csv")

    @api.get("/api/accuracy")
    def accuracy() -> dict[str, Any]:
        return review.accuracy()

    @api.get("/api/runs")
    def runs(mail: str | None = None, pdf: str | None = None) -> dict[str, Any]:
        """?mail=<mail id>: the runs from one mail. ?pdf=<SHA-256>: every run of one PDF."""
        return {"runs": [r.to_json() for r in store.latest(mail_id=mail, pdf_sha256=pdf)]}

    @api.get("/api/runs/{run_id}/flow")
    def run_flow(run_id: str) -> dict[str, Any]:
        """The run's way through the system, oldest first: received, each read and step (which LLM,
        how long, tokens), corrections, stored. Horizon's "Show the flow" asks for it."""
        r = found(run_id)
        return build_flow("HIRO", r, store.reads_for_flow(r.id), store.flow_times(r.id), "Stored")

    @api.get("/api/runs/{run_id}")
    def run(run_id: str, by: str = "") -> dict[str, Any]:
        return review.view(found(run_id), by.strip() or None)

    @api.get("/api/runs/{run_id}/pdf")
    def pdf(run_id: str) -> Response:
        r = found(run_id)
        content = store.pdf(r.id)
        if content is None:
            raise HTTPException(404, "The PDF is gone")
        return Response(content, media_type="application/pdf",
                        headers={"Content-Disposition": f"inline; filename*=UTF-8''{quote(r.title)}"})

    @api.post("/api/runs/{run_id}/store")
    def store_result(run_id: str, body: dict[str, Any] | None = Body(default=None)) -> dict[str, Any]:
        r = found(run_id)
        by = who(body, required=False)
        premiums_saved = review.store_run(r, by)
        if premiums_saved is not None:  # only from READY: pressing twice is harmless
            horizon.stored(r, by)
            worker.wake()  # send it to Horizon now
            log.info("Stored %s%s", r.id, f"; {premiums_saved} premiums for next year" if premiums_saved else "")
        return review.view(found(run_id), by)

    @api.post("/api/runs/{run_id}/corrections")
    def correct(run_id: str, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        r = found(run_id)
        by = who(body)
        changes = body.get("changes")
        if not isinstance(changes, list) or not changes:
            raise HTTPException(400, "No corrections given")
        try:
            summary = review.correct(r, changes, by)
        except CorrectionError as e:
            raise HTTPException(409 if r.status != "READY" else 400, str(e)) from None
        horizon.read(r, summary)  # the card shows the corrected line
        worker.wake()
        return review.view(found(run_id), by)

    @api.post("/api/runs/{run_id}/letter")
    def letter_sent(run_id: str, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        r = found(run_id)
        by = who(body)
        subject, text = str(body.get("subject") or "").strip(), str(body.get("text") or "").strip()
        if not subject or not text:
            raise HTTPException(400, "The letter needs a subject and a text")
        store.add_letter(r.id, subject, text, by)
        log.info("Letter to the policyholder of %s sent by %s", r.id, by)
        return review.view(found(run_id), by)

    @api.post("/api/runs/{run_id}/read-again")
    def read_again(run_id: str) -> dict[str, Any]:
        r = found(run_id)
        if r.status == "STORED":
            raise HTTPException(409, "This run is stored; its card in Horizon is completed")
        if store.read_again(r.id):  # READY -> waiting; the worker reads it and updates the card
            worker.wake()
        return review.view(found(run_id))

    # ---- Horizon's mail handler ----
    @api.post("/inbox")
    async def inbox(request: Request) -> dict[str, Any]:
        """Same hand-over as Horizon's other AI apps: multipart `files` (the PDFs) and
        `note` (the mail as JSON, with mail_id), header Authorization: Bearer <INBOX_TOKEN>.
        Every PDF becomes its own run, with its own card in Horizon."""
        if not settings.inbox_token:
            raise HTTPException(404, "POST /inbox is off (INBOX_TOKEN not set)")
        if not hmac.compare_digest(request.headers.get("authorization", ""), f"Bearer {settings.inbox_token}"):
            raise HTTPException(401, "Wrong inbox token")
        chunks, size = [], 0
        async for chunk in request.stream():  # in memory, never spooled to disk
            size += len(chunk)
            if size > max_bytes * 4:
                raise HTTPException(413, "Too large")
            chunks.append(chunk)
        try:
            form = parse_form(b"".join(chunks), request.headers.get("content-type", ""))
            source = json.loads(form.fields.get("note", ""))
        except ValueError:
            raise HTTPException(400, "Send multipart/form-data with `files` and a JSON `note`")
        if not isinstance(source, dict) or not source.get("mail_id"):
            raise HTTPException(400, "The note must say which mail the PDF came from (mail_id)")
        if not form.files:
            raise HTTPException(400, "No PDF in `files`")
        for name, data in form.files:
            if not data.startswith(b"%PDF"):
                raise HTTPException(400, f"{name} is not a PDF")
            if len(data) > max_bytes:
                raise HTTPException(413, f"{name} is larger than {settings.max_pdf_mb:g} MB")
        placed = []
        for name, data in form.files:
            title = Path(name).name or "invoice.pdf"
            r = store.add(title, data, source)
            horizon.received(r)
            placed.append(title)
            log.info("Received %s as %s", title, r.id)
        worker.wake()
        return {"ok": True, "placed": placed}

    # ---- Horizon's demo controls ----
    def demo(request: Request) -> None:
        if not settings.demo_mode:
            raise HTTPException(404, "Demo mode is off")
        token = request.headers.get("x-demo-token", "")
        if not settings.demo_control_token or not hmac.compare_digest(token, settings.demo_control_token):
            raise HTTPException(403, "Wrong demo control token")

    def demo_status() -> dict[str, Any]:
        store.retry_now()  # Horizon is calling: it is reachable, send what is waiting
        worker.wake()
        return {"app": "HIRO", "paused": worker.paused, "open": store.open_count()}

    @api.get("/demo/status")
    def demo_status_endpoint(request: Request) -> dict[str, Any]:
        demo(request)
        return demo_status()

    @api.post("/demo/pause")
    def demo_pause(request: Request) -> dict[str, Any]:
        demo(request)
        worker.paused = True
        return demo_status()

    @api.post("/demo/resume")
    def demo_resume(request: Request) -> dict[str, Any]:
        demo(request)
        worker.paused = False
        return demo_status()

    @api.post("/demo/reset")
    def demo_reset(request: Request) -> dict[str, Any]:
        demo(request)
        worker.paused = False
        store.reset()
        return {**demo_status(), "started": []}

    @api.get("/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "app": "HIRO",
            "horizon": "configured" if settings.horizon_configured else "not configured",
            "outbox_pending": len(store.pending()),
            "paused": worker.paused,
        }

    # Last: the web page and the pipeline's API catch whatever no route above answered.
    add_web(api, web_dir=settings.web_dir, pipeline_url=settings.pipeline_url,
            timeout=settings.pipeline_timeout, max_body_mb=26)  # the upload page: one PDF of up to max_pdf_mb
    return api
