import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.conftest import guard_test_environment


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("LIFEVAULT_ALLOWED_ROOTS", f"/tmp/test-files{os.pathsep}/vault/archive"),
        ("LIFEVAULT_DB_PATH", "/srv/lifevault/data/lifevault.db"),
        ("LIFEVAULT_UPLOAD_DIR", "/vault-uploads"),
        ("LIFEVAULT_DATA_DIR", "/app/data"),
        ("LIFEVAULT_BACKUP_DIR", "/srv"),
        ("PYTEST_DEBUG_TEMPROOT", "/srv/lifevault"),
    ],
)
def test_guard_rejects_overlapping_production_paths(name, value):
    with pytest.raises(pytest.UsageError, match=f"{name} overlaps a production root"):
        guard_test_environment({name: value})


def test_guard_resolves_symlink_and_accepts_similar_name(tmp_path):
    alias = tmp_path / "apparently-isolated"
    alias.symlink_to("/srv/lifevault", target_is_directory=True)
    with pytest.raises(pytest.UsageError, match="LIFEVAULT_THUMBNAIL_DIR overlaps"):
        guard_test_environment({"LIFEVAULT_THUMBNAIL_DIR": str(alias / "thumbnails")})
    guard_test_environment({"LIFEVAULT_ALLOWED_ROOTS": "/vault-test"})


def test_guard_scrubs_all_feishu_variables_and_bridge_credentials():
    environment = {
        "FEISHU_ENABLED": "true",
        "FEISHU_APP_ID": "fixture-app",
        "FEISHU_APP_SECRET": "sentinel-secret",
        "FEISHU_ALLOWED_CHAT_IDS": "fixture-chat",
        "FEISHU_FUTURE_SETTING": "fixture-setting",
        "LIFEVAULT_AGY_BRIDGE_TOKEN": "sentinel-token",
        "LIFEVAULT_AGY_BRIDGE_URL": "https://fixture.invalid",
        "UNRELATED_SETTING": "keep",
    }
    with pytest.raises(
        pytest.UsageError, match="FEISHU_APP_SECRET, LIFEVAULT_AGY_BRIDGE_TOKEN"
    ) as error:
        guard_test_environment(environment)

    assert environment == {"UNRELATED_SETTING": "keep"}
    assert "sentinel-secret" not in str(error.value)
    assert "sentinel-token" not in str(error.value)


@pytest.mark.parametrize(
    ("arguments", "environment", "diagnostic"),
    [
        (["--basetemp=/vault"], {}, "--basetemp overlaps a production root"),
        ([], {"FEISHU_APP_SECRET": "sentinel-secret"}, "running tests: FEISHU_APP_SECRET"),
    ],
)
def test_pytest_guards_startup_before_collection(arguments, environment, diagnostic):
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", *arguments],
        cwd=Path(__file__).resolve().parents[1],
        env=os.environ | environment,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )

    assert result.returncode == pytest.ExitCode.USAGE_ERROR
    assert diagnostic in result.stderr
    assert "sentinel-secret" not in result.stderr
    assert "collected" not in result.stdout


def test_default_app_configuration_uses_isolated_storage():
    from app.core.config import Config

    config = Config.from_env()
    assert config.data_dir is not None
    assert config.data_dir.name.startswith("lifevault-pytest-")
    assert config.db_path.parent == config.thumbnail_dir.parent == config.data_dir
    assert not (config.allowed_roots or config.upload_dir or config.feishu_enabled)
    assert not (config.feishu_app_secret or config.agy_bridge_url or config.agy_bridge_token)


@pytest.fixture(scope="module")
def environment_after_startup():
    names = (
        "FEISHU_APP_ID",
        "FEISHU_APP_SECRET",
        "LIFEVAULT_AGY_BRIDGE_TOKEN",
        "LIFEVAULT_ADMIN_PASSWORD",
    )
    with pytest.MonkeyPatch.context() as patch:
        for name in names:
            patch.setenv(name, "fixture-only")
        yield names


def test_autouse_fixture_scrubs_credentials_set_after_startup(environment_after_startup):
    assert all(name not in os.environ for name in environment_after_startup)
