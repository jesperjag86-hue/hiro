"""Background loop: read the waiting runs with the pipeline, send Horizon its updates."""

from __future__ import annotations

import logging
import threading
from concurrent.futures import Future, ThreadPoolExecutor

from .horizon import Horizon
from .premiums import PremiumIndexDefaults, with_premium_note
from .reading import PipelineDown, Read, ReadFailed, failed_line, result_line, structured_result
from .settings import RunServiceSettings
from .store import Run, RunStore


class Worker:
    def __init__(self, settings: RunServiceSettings, store: RunStore, horizon: Horizon, read: Read):
        self.settings = settings
        self.store = store
        self.horizon = horizon
        self.read = read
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

    def run_once(self, wait: bool = False) -> None:
        """Starts reading the waiting runs and sends Horizon's updates. With wait=True
        (tests) it returns when the reading is done and its updates are sent."""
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
        if answer is not None and not error:  # a premium invoice: is each increase within the index?
            check = self.store.premium_check(result["values"], PremiumIndexDefaults())
            if check is not None:
                summary = with_premium_note(summary, check)
                result.update(summary=summary, premium_check=check)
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
