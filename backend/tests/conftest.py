from dataclasses import dataclass
from pathlib import Path
from time import monotonic, sleep

import pytest
from fastapi.testclient import TestClient

from app.core.config import Config
from app.main import create_app

API = "/api/v1"
PASSWORD = "local-test-password"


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
    with TestClient(create_app(config)) as client:
        response = client.post(
            f"{API}/auth/login", json={"username": "admin", "password": PASSWORD}
        )
        assert response.status_code == 200, response.text
        yield Vault(
            client, config.allowed_roots[0], config, {"X-CSRF-Token": response.json()["csrf_token"]}
        )
