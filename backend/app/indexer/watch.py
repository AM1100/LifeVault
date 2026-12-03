import logging
from collections.abc import Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from threading import Event, Lock, Thread
from time import monotonic

from sqlalchemy import select
from watchdog.events import FileSystemEventHandler
from watchdog.observers.polling import PollingObserverVFS

from app.core.errors import ApiError
from app.indexer.local_inbox import receive_local
from app.models.tables import data_sources
from app.repositories import jobs, sources

logger = logging.getLogger(__name__)
DEBOUNCE = 0.4
REFRESH = 5.0


@dataclass(frozen=True)
class WatchScope:
    source_id: str
    root: Path
    patterns: tuple[str, ...]


class Handler(FileSystemEventHandler):
    def __init__(self, manager, source_id):
        self.manager = manager
        self.source_id = source_id

    def on_any_event(self, _event):
        self.manager.changed(self.source_id)


class WatchManager:
    def __init__(self, db, guard, runner, *, inbox=None, config=None):
        self.db = db
        self.guard = guard
        self.runner = runner
        self.inbox = inbox
        self.config = config
        self.stop_signal = Event()
        self.work = Event()
        self.refresh = Event()
        self.lock = Lock()
        self.dirty = {}
        self.watches = {}
        self.thread = Thread(target=self.run, name="lifevault-watch", daemon=True)

    def start(self):
        self.refresh.set()
        self.thread.start()

    def stop(self):
        self.stop_signal.set()
        self.work.set()
        self.thread.join()
        for root in list(self.watches):
            self.remove(root)

    def notify(self):
        self.refresh.set()
        self.work.set()

    def changed(self, source_id):
        with self.lock:
            self.dirty[source_id] = monotonic() + DEBOUNCE
        self.work.set()

    def ready(self):
        now = monotonic()
        with self.lock:
            ids = [key for key, deadline in self.dirty.items() if deadline <= now]
            for key in ids:
                del self.dirty[key]
            return ids

    def run(self):
        last_refresh = 0.0
        while not self.stop_signal.is_set():
            self.work.clear()
            try:
                changed = self.ready()
                if changed:
                    self.queue_changes(changed)
                if self.refresh.is_set() or monotonic() - last_refresh >= REFRESH:
                    self.refresh.clear()
                    self.sync()
                    last_refresh = monotonic()
                    if self.inbox is not None and self.config.local_inbox_dir is not None:
                        if receive_local(
                            self.inbox, self.config.local_inbox_dir, self.config.max_bytes
                        ):
                            self.runner.notify()
            except Exception:
                logger.warning("File monitoring could not refresh its watches.")
            self.work.wait(DEBOUNCE)

    def queue_changes(self, ids: Sequence[str]):
        created = False
        with self.db.write() as conn:
            watched = (
                conn.execute(
                    select(data_sources).where(
                        data_sources.c.id.in_(ids),
                        data_sources.c.enabled.is_(True),
                        data_sources.c.watch_enabled.is_(True),
                    )
                )
                .mappings()
                .all()
            )
            for source in watched:
                if not jobs.pending(conn, source["id"], "scan"):
                    jobs.queue(conn, source["id"], "incremental")
                    created = True
        if created:
            self.runner.notify()

    def scopes(self):
        with self.db.read() as conn:
            rows = conn.execute(
                select(data_sources).where(
                    data_sources.c.enabled.is_(True),
                    data_sources.c.watch_enabled.is_(True),
                )
            ).mappings()
            for source in rows:
                try:
                    root, patterns = sources.policy(conn, self.guard, source)
                except ApiError:
                    continue
                yield WatchScope(source["id"], root, tuple(patterns))

    def list_directory(self, raw):
        with self.guard.list_directory(Path(raw)) as entries:
            yield from entries

    def add(self, scope: WatchScope):
        observer = PollingObserverVFS(
            stat=partial(self.guard.watch_stat, scope.root, scope.patterns),
            listdir=self.list_directory,
            polling_interval=1.0,
        )
        observer.schedule(Handler(self, scope.source_id), str(scope.root), recursive=True)
        try:
            observer.start()
        except OSError:
            observer.unschedule_all()
            return
        self.watches[scope.root] = (scope, observer)
        self.changed(scope.source_id)

    def remove(self, root):
        _, observer = self.watches.pop(root)
        observer.stop()
        observer.join()

    def sync(self):
        scopes = {scope.root: scope for scope in self.scopes()}
        for root, (scope, observer) in list(self.watches.items()):
            if scopes.get(root) != scope or not any(
                emitter.is_alive() for emitter in observer.emitters
            ):
                self.remove(root)
        for root, scope in scopes.items():
            if self.stop_signal.is_set():
                break
            if root not in self.watches:
                self.add(scope)
