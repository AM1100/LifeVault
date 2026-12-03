import asyncio
import random
from contextlib import contextmanager, suppress
from threading import Event, Lock, Thread
from time import monotonic

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.core.errors import ApiError
from app.database.engine import timestamp, utcnow
from app.feishu import store
from app.feishu.assistant import Assistant
from app.feishu.transport import Transport, receive_events
from app.models.tables import feishu_events
from app.models.tables import settings as settings_table
from app.repositories.settings import FEISHU_DEFAULTS, preferences, save


class Worker:
    def __init__(self, db, config, guard, runner):
        self.db = db
        self.config = config
        self.guard = guard
        self.runner = runner
        self.transport = Transport(config)
        self.floor = store.ReplayFloor(config.data_dir or config.db_path.parent)
        self.state = "disabled"
        self.last_connected = None
        self.last_event = None
        self.last_error = None
        self.ending = Event()
        self.wake = Event()
        self.reconfigure = Event()
        self.paused = Event()
        self.dispatch_gate = Lock()
        self.ingress_gate = Lock()
        self.floor_valid = False
        self.loop = None
        self.socket_task = None
        self.threads = []
        self.assistant = Assistant(self)

    @property
    def configured(self):
        return bool(
            self.config.feishu_app_id
            and self.config.feishu_app_secret
            and self.config.feishu_allowed_chat_ids
        )

    def settings(self):
        with self.db.read() as conn:
            values = preferences(conn)
        return {
            **{key: values[key] for key in FEISHU_DEFAULTS},
            "deploy_enabled": self.config.feishu_enabled,
            "effective_enabled": bool(
                self.config.feishu_enabled
                and self.configured
                and values["feishu_enabled_override"] is not False
            ),
        }

    def status(self):
        current = self.settings()
        effective = current["effective_enabled"]
        with self.db.read() as conn:
            pending = store.count_pending(conn)
        state = self.state
        if not current["deploy_enabled"] or current["feishu_enabled_override"] is False:
            state = "disabled"
        elif not self.configured or not self.floor_valid:
            state = "misconfigured"
        return {
            "state": state,
            "deploy_enabled": self.config.feishu_enabled,
            "effective_enabled": effective,
            "credentials_configured": bool(
                self.config.feishu_app_id and self.config.feishu_app_secret
            ),
            "app_id_configured": bool(self.config.feishu_app_id),
            "app_secret_configured": bool(self.config.feishu_app_secret),
            "allowed_chat_count": len(self.config.feishu_allowed_chat_ids),
            "allowed_open_id_count": len(self.config.feishu_allowed_open_ids),
            "last_connected_at": timestamp(self.last_connected),
            "last_event_at": timestamp(self.last_event),
            "last_error_code": self.last_error[0] if self.last_error else None,
            "last_error_message": self.last_error[1] if self.last_error else None,
            "queued_events": pending,
        }

    def active(self):
        return (
            self.floor_valid
            and not self.paused.is_set()
            and not self.ending.is_set()
            and self.settings()["effective_enabled"]
        )

    def permitted(self, row):
        return self.active() and store.authorized(self.config, row["chat_id"], row["open_id"])

    def ingest(self, raw):
        if not self.ingress_gate.acquire(blocking=False):
            return False
        try:
            row = store.normalize_event(self.config, raw, self.floor.value)
            if row is None:
                return True
            if not self.active():
                return False
            accepted = store.enqueue(self.db, row)
            if accepted:
                self.last_event = utcnow()
                self.wake.set()
            return accepted
        except SQLAlchemyError:
            return False
        finally:
            self.ingress_gate.release()

    def check_floor(self, *, advance=False):
        try:
            with self.db.read() as conn:
                marker = conn.scalar(
                    select(settings_table.c.value_json).where(
                        settings_table.c.key == "__feishu_floor_initialized"
                    )
                )
            self.floor.persist(advance=advance, require_existing=marker == "true")
            if marker is None:
                with self.db.write() as conn:
                    save(conn, {"__feishu_floor_initialized": True})
        except (OSError, ValueError, SQLAlchemyError):
            self.floor_valid = False
            self.state = "misconfigured"
            self.last_error = (
                "FEISHU_REPLAY_FLOOR",
                "Feishu replay protection could not be persisted.",
            )
            return False
        self.floor_valid = True
        return True

    def start(self):
        if not (self.config.feishu_enabled and self.configured):
            return
        if not self.check_floor():
            return
        store.recover(self.db)
        self.threads = [
            Thread(target=self.socket_forever, name="lifevault-feishu-ws", daemon=True),
            Thread(target=self.dispatch_forever, name="lifevault-feishu-dispatch", daemon=True),
        ]
        for thread in self.threads:
            thread.start()

    def cancel_socket(self):
        loop, task = self.loop, self.socket_task
        if loop and task:
            with suppress(RuntimeError):
                loop.call_soon_threadsafe(task.cancel)
        self.reconfigure.set()
        self.wake.set()

    def stop(self):
        self.ending.set()
        self.state = "stopping"
        self.cancel_socket()
        for thread in self.threads:
            thread.join(timeout=48)

    def notify(self):
        self.cancel_socket()

    def connected(self):
        self.last_connected = utcnow()
        self.last_error = None
        self.state = "connected"

    def socket_forever(self):
        asyncio.run(self.socket_loop())

    async def socket_loop(self):
        self.loop = asyncio.get_running_loop()
        backoff = 1
        while not self.ending.is_set():
            previous = self.last_connected
            try:
                if not self.active():
                    self.state = "disabled" if self.floor_valid else "misconfigured"
                    await asyncio.sleep(0.5)
                    continue
                self.state = "reconnecting" if self.last_connected else "connecting"
                self.reconfigure.clear()
                self.socket_task = asyncio.create_task(
                    receive_events(self.transport, self.ingest, self.connected)
                )
                await self.socket_task
            except asyncio.CancelledError:
                backoff = 1
                continue
            except Exception:
                self.state = "reconnecting"
                self.last_error = (
                    "FEISHU_CONNECTION_FAILED",
                    "The Feishu connection was interrupted.",
                )
                if self.last_connected != previous:
                    backoff = 1
                # Sleep in short intervals so runtime disable and shutdown are responsive.
                until = monotonic() + random.uniform(backoff / 2, backoff)
                while (
                    monotonic() < until
                    and not self.ending.is_set()
                    and not self.reconfigure.is_set()
                ):
                    await asyncio.sleep(0.25)
                backoff = min(60, backoff * 2)
            finally:
                self.socket_task = None

    def dispatch_forever(self):
        next_cleanup = 0
        while not self.ending.is_set():
            try:
                with self.dispatch_gate:
                    if self.active():
                        if monotonic() >= next_cleanup:
                            store.cleanup(self.db)
                            next_cleanup = monotonic() + 300
                        with self.db.read() as conn:
                            pending = store.count_pending(conn)
                        row = store.claim(self.db) if pending else None
                        if row is not None:
                            self.process(row)
                            continue
            except SQLAlchemyError:
                self.last_error = (
                    "FEISHU_DATABASE_BUSY",
                    "Feishu storage is temporarily unavailable.",
                )
            self.wake.wait(0.6)
            self.wake.clear()

    def process(self, row):
        try:
            self.assistant.dispatch(row)
        except Exception:
            with self.db.read() as conn:
                applied = conn.scalar(
                    select(feishu_events.c.effect_state).where(feishu_events.c.id == row["id"])
                )
            if applied == "prepared":
                with suppress(Exception):
                    self.assistant.reply(
                        row, "操作未完成，请在 LifeVault 网页检查。", purpose="error"
                    )
            store.finish(
                self.db,
                row,
                "needs_review" if applied != "none" else "failed",
                error="The Feishu operation did not complete. Check LifeVault before retrying.",
            )

    @contextmanager
    def restore_barrier(self):
        self.paused.set()
        self.cancel_socket()
        try:
            with self.dispatch_gate, self.ingress_gate:
                with self.db.read() as conn:
                    keep_disabled = preferences(conn)["feishu_enabled_override"] is False
                needs_floor = self.config.feishu_enabled or self.floor.path.exists()
                if needs_floor and not self.check_floor(advance=True):
                    raise ApiError(
                        409, "FEISHU_REPLAY_FLOOR", "Feishu replay protection is unavailable."
                    )
                yield
                if keep_disabled or needs_floor:
                    with self.db.write() as conn:
                        if keep_disabled:
                            save(conn, {"feishu_enabled_override": False})
                        if needs_floor:
                            save(conn, {"__feishu_floor_initialized": True})
        finally:
            if self.floor_valid or not self.config.feishu_enabled:
                self.paused.clear()
            self.wake.set()
