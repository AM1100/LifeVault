from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from threading import Condition
from uuid import uuid4

from alembic import command
from alembic.config import Config as AlembicConfig
from sqlalchemy import URL, Connection, Engine, create_engine, event


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def new_id() -> str:
    return str(uuid4())


def timestamp(value: datetime | None) -> str | None:
    return value.isoformat(timespec="microseconds") + "Z" if value is not None else None


def make_engine(path: Path) -> Engine:
    path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(
        URL.create("sqlite", database=str(path.absolute())), hide_parameters=True
    )

    @event.listens_for(engine, "connect")
    def configure(connection, _):
        cursor = connection.cursor()
        try:
            cursor.execute("PRAGMA busy_timeout=5000")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA temp_store=MEMORY")
        finally:
            cursor.close()

    return engine


class Database:
    def __init__(self, path: Path):
        self.path = path.absolute()
        self.engine = make_engine(self.path)
        self.condition = Condition()
        self.active_connections = 0
        self.maintenance_active = False

    def migrate(self) -> None:
        root = Path(__file__).resolve().parents[2]
        config = AlembicConfig(str(root / "alembic.ini"))
        with self.write() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
            connection.exec_driver_sql("SELECT 1 FROM assets_fts LIMIT 1")

    @contextmanager
    def connect_access(self) -> Iterator[None]:
        with self.condition:
            self.condition.wait_for(lambda: not self.maintenance_active)
            self.active_connections += 1
        try:
            yield
        finally:
            with self.condition:
                self.active_connections -= 1
                self.condition.notify_all()

    @contextmanager
    def maintenance(self) -> Iterator[None]:
        with self.condition:
            self.condition.wait_for(lambda: not self.maintenance_active)
            self.maintenance_active = True
            self.condition.wait_for(lambda: self.active_connections == 0)
        try:
            self.engine.dispose()
            yield
        finally:
            with self.condition:
                self.maintenance_active = False
                self.condition.notify_all()

    @contextmanager
    def read(self) -> Iterator[Connection]:
        with self.connect_access(), self.engine.connect() as connection:
            connection.exec_driver_sql("BEGIN")
            yield connection

    @contextmanager
    def write(self, *, busy_timeout: int | None = None) -> Iterator[Connection]:
        with self.connect_access(), self.engine.begin() as connection:
            if busy_timeout is not None:
                connection.exec_driver_sql(f"PRAGMA busy_timeout={int(busy_timeout)}")
            try:
                connection.exec_driver_sql("BEGIN IMMEDIATE")
                yield connection
            finally:
                if busy_timeout is not None:
                    connection.exec_driver_sql("PRAGMA busy_timeout=5000")
