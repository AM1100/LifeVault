import os
import re
import sys
from dataclasses import dataclass, field
from ipaddress import IPv6Address, ip_address
from pathlib import Path

SQLITE_SIDECAR_SUFFIXES = ("", "-wal", "-shm", "-journal")
VERSION = "0.4.1-rc.1"

DEFAULT_AGY_L2_MODEL = "gemini-4-hydrogen-low"
DEFAULT_AGY_L3_MODEL = "gemini-4-hydrogen-medium"
DEFAULT_AGY_ALLOWED_MODELS = frozenset({DEFAULT_AGY_L2_MODEL, DEFAULT_AGY_L3_MODEL})
BLOCKED_AGY_MODELS = frozenset({"gemini-4-hydrogen-high", "gemini-4-hydrogen-xhigh"})
AGY_MODEL_PATTERN = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,119}"


def env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    if value.lower() in {"true", "1", "yes"}:
        return True
    if value.lower() in {"false", "0", "no"}:
        return False
    raise ValueError(f"Invalid boolean for {name}")


def env_ids(name: str) -> frozenset[str]:
    return frozenset(os.getenv(name, "").replace(",", " ").split())


def positive_int(name: str, default: int) -> int:
    value = int(os.getenv(name, str(default)))
    if value < 1:
        raise ValueError(f"{name} must be positive")
    return value


def bind_host_from_env() -> str:
    host = os.getenv("UVICORN_HOST", os.getenv("LIFEVAULT_HOST", "127.0.0.1"))
    # The standard Uvicorn command may override the configured bind address.
    executable = Path(sys.argv[0]) if sys.argv else Path()
    if executable.name == "uvicorn" or (
        executable.name == "__main__.py" and executable.parent.name == "uvicorn"
    ):
        for index, argument in enumerate(sys.argv[1:], start=1):
            if argument == "--host" and index + 1 < len(sys.argv):
                host = sys.argv[index + 1]
            elif argument.startswith("--host="):
                host = argument.partition("=")[2]
    return host


def is_loopback(host: str) -> bool:
    if host.rstrip(".").casefold() == "localhost":
        return True
    try:
        address = ip_address(host)
    except ValueError:
        return False
    if isinstance(address, IPv6Address) and address.ipv4_mapped:
        return address.ipv4_mapped.is_loopback
    return address.is_loopback


def overlap(first: Path, second: Path) -> bool:
    return first.is_relative_to(second) or second.is_relative_to(first)


@dataclass(frozen=True)
class Config:
    db_path: Path
    thumbnail_dir: Path
    allowed_roots: tuple[Path, ...] = ()
    data_dir: Path | None = None
    admin_username: str = "admin"
    admin_password: str | None = None
    cookie_secure: bool = False
    session_ttl_hours: int = 168
    max_file_size_mb: int = 50
    parse_timeout_seconds: int = 15
    cors_origins: tuple[str, ...] = ()
    development: bool = True
    bind_host: str = "127.0.0.1"
    upload_dir: Path | None = None
    local_inbox_dir: Path | None = None
    backup_dir: Path | None = None
    models_dir: Path | None = None
    agy_bridge_url: str = ""
    agy_bridge_token: str = ""
    agy_timeout_seconds: int = 120
    agy_l2_model: str = DEFAULT_AGY_L2_MODEL
    agy_l3_model: str = DEFAULT_AGY_L3_MODEL
    agy_allowed_models: frozenset[str] = DEFAULT_AGY_ALLOWED_MODELS
    feishu_enabled: bool = False
    feishu_app_id: str = ""
    feishu_app_secret: str = field(default="", repr=False)
    feishu_allowed_chat_ids: frozenset[str] = frozenset()
    feishu_allowed_open_ids: frozenset[str] = frozenset()
    feishu_web_base_url: str = ""

    def __post_init__(self) -> None:
        state = self.data_dir or self.db_path.parent
        backups = (self.backup_dir or state / "backups").resolve()
        models = (self.models_dir or state / "models").resolve()
        database = self.db_path.resolve()
        private_storage = [
            self.thumbnail_dir.resolve(),
            *(Path(f"{database}{suffix}") for suffix in SQLITE_SIDECAR_SUFFIXES),
        ]
        for name, root in (("LIFEVAULT_BACKUP_DIR", backups), ("LIFEVAULT_MODELS_DIR", models)):
            if any(overlap(root, path) for path in private_storage):
                raise ValueError(f"{name} must be separate from SQLite and thumbnails.")
            private_storage.append(root)
        object.__setattr__(self, "backup_dir", backups)
        object.__setattr__(self, "models_dir", models)

        if self.local_inbox_dir is not None:
            local = self.local_inbox_dir.resolve()
            excluded = [*private_storage, *self.allowed_roots]
            if self.upload_dir is not None:
                excluded.append(self.upload_dir)
            if self.upload_dir is None or any(overlap(local, path.resolve()) for path in excluded):
                raise ValueError(
                    "LIFEVAULT_LOCAL_INBOX_DIR requires separate managed upload storage."
                )
            object.__setattr__(self, "local_inbox_dir", local)
        if self.upload_dir is None:
            return
        root = self.upload_dir.resolve()
        if any(overlap(root, path) for path in private_storage):
            raise ValueError(
                "LIFEVAULT_UPLOAD_DIR must be separate from SQLite and thumbnails, backups and models."
            )
        if self.data_dir is not None and self.data_dir.resolve().is_relative_to(root):
            raise ValueError("LIFEVAULT_UPLOAD_DIR cannot contain the LifeVault state directory.")
        object.__setattr__(self, "upload_dir", root)

    @classmethod
    def from_env(cls) -> "Config":
        data_dir = Path(os.getenv("LIFEVAULT_DATA_DIR", "./data"))
        environment = os.getenv("LIFEVAULT_ENV", "development")
        upload_dir = os.getenv("LIFEVAULT_UPLOAD_DIR")
        local_inbox_dir = os.getenv("LIFEVAULT_LOCAL_INBOX_DIR")
        backup_dir = os.getenv("LIFEVAULT_BACKUP_DIR")
        models_dir = os.getenv("LIFEVAULT_MODELS_DIR")
        return cls(
            db_path=Path(os.getenv("LIFEVAULT_DB_PATH", str(data_dir / "lifevault.db"))),
            thumbnail_dir=Path(os.getenv("LIFEVAULT_THUMBNAIL_DIR", str(data_dir / "thumbnails"))),
            data_dir=data_dir,
            allowed_roots=tuple(
                Path(root)
                for root in os.getenv("LIFEVAULT_ALLOWED_ROOTS", "").split(os.pathsep)
                if root
            ),
            admin_username=os.getenv("LIFEVAULT_ADMIN_USERNAME", "admin"),
            admin_password=os.getenv("LIFEVAULT_ADMIN_PASSWORD") or None,
            cookie_secure=env_bool("LIFEVAULT_COOKIE_SECURE", environment == "production"),
            session_ttl_hours=positive_int("LIFEVAULT_SESSION_TTL_HOURS", 168),
            max_file_size_mb=positive_int("LIFEVAULT_MAX_FILE_SIZE_MB", 50),
            parse_timeout_seconds=positive_int("LIFEVAULT_PARSE_TIMEOUT_SECONDS", 15),
            cors_origins=tuple(
                value.strip()
                for value in os.getenv("LIFEVAULT_CORS_ORIGINS", "").split(",")
                if value.strip() and value.strip() != "*"
            ),
            development=environment == "development",
            bind_host=bind_host_from_env(),
            upload_dir=Path(upload_dir) if upload_dir else None,
            local_inbox_dir=Path(local_inbox_dir) if local_inbox_dir else None,
            backup_dir=Path(backup_dir) if backup_dir else None,
            models_dir=Path(models_dir) if models_dir else None,
            agy_bridge_url=os.getenv("LIFEVAULT_AGY_BRIDGE_URL", "").strip(),
            agy_bridge_token=os.getenv("LIFEVAULT_AGY_BRIDGE_TOKEN", ""),
            agy_timeout_seconds=positive_int("LIFEVAULT_AGY_TIMEOUT_SECONDS", 120),
            agy_l2_model=os.getenv("LIFEVAULT_AGY_L2_MODEL", DEFAULT_AGY_L2_MODEL).strip(),
            agy_l3_model=os.getenv("LIFEVAULT_AGY_L3_MODEL", DEFAULT_AGY_L3_MODEL).strip(),
            agy_allowed_models=(
                env_ids("LIFEVAULT_AGY_ALLOWED_MODELS")
                if "LIFEVAULT_AGY_ALLOWED_MODELS" in os.environ
                else DEFAULT_AGY_ALLOWED_MODELS
            ),
            feishu_enabled=env_bool("FEISHU_ENABLED", False),
            feishu_app_id=os.getenv("FEISHU_APP_ID", "").strip(),
            feishu_app_secret=os.getenv("FEISHU_APP_SECRET", ""),
            feishu_allowed_chat_ids=env_ids("FEISHU_ALLOWED_CHAT_IDS"),
            feishu_allowed_open_ids=env_ids("FEISHU_ALLOWED_OPEN_IDS"),
            feishu_web_base_url=os.getenv("FEISHU_WEB_BASE_URL", "").strip(),
        )

    def agy_model_allowed(self, model: str) -> bool:
        return (
            isinstance(model, str)
            and re.fullmatch(AGY_MODEL_PATTERN, model) is not None
            and model.casefold() not in BLOCKED_AGY_MODELS
            and model in self.agy_allowed_models
        )

    @property
    def max_bytes(self) -> int:
        return self.max_file_size_mb * 1024 * 1024
