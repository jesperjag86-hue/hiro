"""Background loop: read the waiting runs with the pipeline, send Horizon its updates."""

from __future__ import annotations

import logging
import threading
import time
from typing import TYPE_CHECKING
from concurrent.futures import Future, ThreadPoolExecutor

from integrations.horizon import Horizon
from integrations.pipeline import PipelineDown, Read, ReadFailed, failed_line, result_line, structured_result
from service.settings import RunServiceSettings
from database import Run, RunStore

if TYPE_CHECKING:
    from .review import Review


class Worker:
    def __init__(self, settings: RunServiceSettings, store: RunStore, horizon: Horizon, read: Read,
                 review: Review | None = None):
        self.settings = settings
        self.store = store
        self.horizon = horizon
        self.read = read
        self.review = review  # the checks after a read, and the due date warnings
        self._due_checked = 0.0
        self.paused = False  # Horizon's demo control "Pause AI apps": waiting runs stay waiting
        self.log = logging.getLogger("hiro.runs.worker")
        self._pool = ThreadPoolExecutor(max_workers=settings.read_workers, thread_name_prefix="hiro-read")
        # Runs handed to the pool: they stay STAGED (Staging on the board) until a
        # reading thread actually starts them, so nothing shows as Reading while it waits.
        self._queued: set[str] = set()
        self._queued_lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def warn_due(self, every_seconds: float = 300) -> int:
        """Puts a warning on the card of every result not stored that became due soon or
        overdue (at most every few minutes). Returns how many cards were updated."""
        if self.review is None or time.monotonic() - self._due_checked < every_seconds:
            return 0
        self._due_checked = time.monotonic()
        warned = self.review.due_warnings()
        for run, line in warned:
            self.horizon.read(run, line)
            self.log.info("Due date warning on %s: %s", run.id, line[:80])
        return len(warned)

    def run_once(self, wait: bool = False) -> None:
        """Starts reading the waiting runs and sends Horizon's updates. With wait=True
        (tests) it returns when the reading is done and its updates are sent."""
        try:
            self.warn_due()
        except Exception:
            self.log.exception("Due date warnings failed")
        self.horizon.flush()
        futures: list[Future[None]] = []
        if not self.paused:
            for run in self.store.waiting():
                with self._queued_lock:
                    if run.id in self._queued:
                        continue
                    self._queued.add(run.id)
                futures.append(self._pool.submit(self._read, run))
        self.horizon.flush()
        if wait:
            for f in futures:
                f.result()
            self.horizon.flush()

    def _read(self, run: Run) -> None:
        try:
            # Paused meanwhile: stays waiting. Gone (demo reset) or taken: nothing to do.
            if self.paused or not self.store.start(run.id):  # STAGED -> RUNNING, at most once
                return
            self._read_now(run)
        finally:
            with self._queued_lock:
                self._queued.discard(run.id)

    def _read_now(self, run: Run) -> None:
        self.horizon.reading(run)
        self.wake()  # the card moves to Running now, not after the read
        answer, error, summary = None, None, ""
        try:
            pdf = self.store.pdf(run.id)
            if pdf is None:
                raise ReadFailed("the PDF is not in the database")
            answer = self.read(pdf, run.title)
            summary, error = result_line(answer)
        except PipelineDown:
            # Not the invoice's fault: it waits (its card stays in Running) and is tried next round.
            self.log.warning("The pipeline could not be reached; %s waits and is tried again", run.id)
            self.store.back_to_waiting(run.id)
            return
        except ReadFailed as e:
            error, summary = str(e), failed_line(str(e))
        except Exception as e:  # unexpected: still finish the run, so a person sees it
            self.log.exception("Reading %s failed", run.id)
            error = f"unexpected error ({type(e).__name__})"
            summary = failed_line(error)
        result = structured_result(answer, summary, error)
        if answer is not None and not error and self.review is not None:
            try:  # the premium index and the checks (tax, policy, duplicates, payment, ...)
                result = self.review.after_read(run, result)
                summary = result["summary"]
            except Exception:  # a check must never stop the result from reaching the board
                self.log.exception("Checking %s failed", run.id)
        if self.store.finish(run.id, answer, result, error):  # False: removed meanwhile (demo reset)
            self.horizon.read(run, summary)  # Horizon's card shows the summary line
            self.log.info("Read %s: %s", run.id, summary)
        self.wake()

    # ---- background thread ----
    def wake(self) -> None:
        self._wake.set()

    def start(self) -> None:
        resumed = self.store.back_to_waiting()
        if resumed:
            self.log.info("%s run(s) that were being read when the service stopped are read again", resumed)
        threading.Thread(target=self._fill_in_card_numbers, name="hiro-card-numbers", daemon=True).start()
        self._thread = threading.Thread(target=self._loop, name="hiro-runs", daemon=True)
        self._thread.start()

    def _fill_in_card_numbers(self) -> None:
        try:
            found = self.horizon.fill_in_card_numbers()
            if found:
                self.log.info("Card numbers from Horizon filled in for %s run(s)", found)
        except Exception:
            self.log.exception("Could not fill in card numbers from Horizon")

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=10)
        self._pool.shutdown(wait=False, cancel_futures=True)

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.run_once()
            except Exception:
                self.log.exception("Worker round failed")
            self._wake.wait(self.settings.poll_seconds)
            self._wake.clear()
