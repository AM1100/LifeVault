from __future__ import annotations

import os
from collections.abc import MutableMapping
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from fastapi.testclient import TestClient

    from app.core.config import Config

API = "/api/v1"
PASSWORD = "local-test-password"
PRODUCTION_ROOTS = (
    Path("/vault"),
    Path("/vault-uploads"),
    Path("/srv/lifevault"),
    Path("/app/data"),
)
STORAGE_VARIABLES = (
    "LIFEVAULT_DATA_DIR",
    "LIFEVAULT_DB_PATH",
    "LIFEVAULT_THUMBNAIL_DIR",
    "LIFEVAULT_ALLOWED_ROOTS",
    "LIFEVAULT_UPLOAD_DIR",
    "LIFEVAULT_LOCAL_INBOX_DIR",
    "LIFEVAULT_BACKUP_DIR",
    "LIFEVAULT_MODELS_DIR",
)
TEMP_VARIABLES = ("TMPDIR", "TEMP", "TMP", "PYTEST_DEBUG_TEMPROOT")
CREDENTIAL_VARIABLES = (
    "FEISHU_APP_SECRET",
    "LIFEVAULT_AGY_BRIDGE_TOKEN",
    "LIFEVAULT_ADMIN_PASSWORD",
    "LIFEVAULT_SECRET_KEY",
)


def strip_external_environment(environ: MutableMapping[str, str]) -> list[str]:
    credentials = [name for name in CREDENTIAL_VARIABLES if environ.get(name)]
    for name in tuple(environ):
        if (
            name.startswith("FEISHU_")
            or name in CREDENTIAL_VARIABLES
            or name == "LIFEVAULT_AGY_BRIDGE_URL"
        ):
            del environ[name]
    return credentials


def guard_test_environment(
    environ: MutableMapping[str, str], *, basetemp: str | Path | None = None
) -> None:
    credentials = strip_external_environment(environ)

    paths: dict[str, list[str | Path]] = {
        name: [environ[name]] for name in (*STORAGE_VARIABLES, *TEMP_VARIABLES) if environ.get(name)
    }
    paths["LIFEVAULT_ALLOWED_ROOTS"] = environ.get("LIFEVAULT_ALLOWED_ROOTS", "").split(os.pathsep)
    if basetemp is not None:
        paths["--basetemp"] = [basetemp]

    protected = {*PRODUCTION_ROOTS, *(root.resolve() for root in PRODUCTION_ROOTS)}
    for name, values in paths.items():
        for value in filter(None, values):
            try:
                candidates = (Path(os.path.abspath(value)), Path(value).resolve())
            except (OSError, RuntimeError, ValueError):
                raise pytest.UsageError(f"Test isolation: cannot resolve {name}.") from None
            if any(
                candidate.is_relative_to(root) or root.is_relative_to(candidate)
                for candidate in candidates
                for root in protected
            ):
                raise pytest.UsageError(f"Test isolation: {name} overlaps a production root.")

    if credentials:
        raise pytest.UsageError(
            "Test isolation: remove credential variables before running tests: "
            + ", ".join(credentials)
            + "."
        )


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config: pytest.Config) -> None:
    guard_test_environment(os.environ, basetemp=config.getoption("basetemp"))

    # app.main builds its default app on import, so isolate those defaults before collection.
    scratch = TemporaryDirectory(prefix="lifevault-pytest-")
    config.add_cleanup(scratch.cleanup)
    patch = pytest.MonkeyPatch()
    config.add_cleanup(patch.undo)
    for name in STORAGE_VARIABLES:
        patch.delenv(name, raising=False)
    patch.setenv("LIFEVAULT_DATA_DIR", scratch.name)


@pytest.fixture(autouse=True)
def _strip_external_environment_before_test():
    strip_external_environment(os.environ)


@dataclass
class Vault:
    client: TestClient
    root: Path
    config: Config
    csrf: dict

    def register(self, **payload):
        response = self.client.post(
            f"{API}/sources",
            headers=self.csrf,
            json={"name": "Test vault", "root_path": str(self.root), **payload},
        )
        assert response.status_code == 201, response.text
        return response.json()["id"]

    def scan(self, source_id, mode="incremental"):
        response = self.client.post(
            f"{API}/sources/{source_id}/scan",
            headers=self.csrf,
            json={"mode": mode},
        )
        assert response.status_code == 202, response.text
        assert response.json()["status"] == "pending"
        result = self.wait(response.json()["id"])
        assert result["status"] == "completed", result
        return result

    def wait(self, job_id):
        deadline = monotonic() + 15
        while monotonic() < deadline:
            response = self.client.get(f"{API}/jobs/{job_id}")
            assert response.status_code == 200, response.text
            result = response.json()
            if result["status"] in {"completed", "cancelled", "failed"}:
                return result
            sleep(0.04)
        pytest.fail(f"Job {job_id} did not finish.")

    def assets(self, **params):
        response = self.client.get(f"{API}/assets", params=params)
        assert response.status_code == 200, response.text
        return response.json()["items"]

    def search(self, query, **params):
        response = self.client.get(
            f"{API}/search", params={"q": query, "mode": "keyword", **params}
        )
        assert response.status_code == 200, response.text
        return response.json()


@pytest.fixture
def config(tmp_path):
    from app.core.config import Config

    root = tmp_path / "vault"
    root.mkdir()
    return Config(
        db_path=tmp_path / "db" / "vault.sqlite",
        thumbnail_dir=tmp_path / "thumbnails",
        allowed_roots=(root,),
        admin_password=PASSWORD,
        max_file_size_mb=1,
    )


@pytest.fixture
def vault(config):
    from fastapi.testclient import TestClient

    from app.main import create_app

    with TestClient(create_app(config)) as client:
        response = client.post(
            f"{API}/auth/login", json={"username": "admin", "password": PASSWORD}
        )
        assert response.status_code == 200, response.text
        yield Vault(
            client, config.allowed_roots[0], config, {"X-CSRF-Token": response.json()["csrf_token"]}
        )
