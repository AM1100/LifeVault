"""Bounded service work outside the single indexing worker."""

import logging
from threading import Event, Thread
from time import monotonic

from app.database.engine import utcnow

logger = logging.getLogger(__name__)


class Maintenance:
    def __init__(self, operations, delivery, monitor):
        self.operations, self.delivery, self.monitor = operations, delivery, monitor
        self.stop_signal, self.wake = Event(), Event()
        self.thread = Thread(target=self.run, name="lifevault-maintenance", daemon=True)
        self.file_worker = Thread(
            target=self.run_operations, name="lifevault-operations", daemon=True
        )

    def start(self):
        self.thread.start()
        self.file_worker.start()

    def notify(self):
        self.wake.set()

    def stop(self):
        self.stop_signal.set()
        self.wake.set()
        self.thread.join()
        self.file_worker.join()

    def run_operations(self):
        while not self.stop_signal.is_set():
            try:
                if self.operations.step():
                    continue
            except Exception:
                logger.warning("An asset operation pass could not finish.")
            self.stop_signal.wait(0.5)

    def run(self):
        now = monotonic()
        next_health, next_provider, next_brief = now + 20, now + 60, now
        while not self.stop_signal.is_set():
            self.wake.clear()
            now = monotonic()
            try:
                if now >= next_health:
                    next_health = now + 30
                    provider = now >= next_provider
                    if provider:
                        next_provider = now + 300
                    self.monitor.check(provider=provider)
                if now >= next_brief:
                    next_brief = now + 60
                    self.delivery.schedule(utcnow())
                if self.delivery.step():
                    continue
            except Exception:
                logger.warning("A maintenance pass could not finish.")
            self.wake.wait(1)
