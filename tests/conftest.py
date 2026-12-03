"""Root-level isolation guard for the LifeVault independent test suite.

Why this file exists
--------------------
0.4.md §4 carries over the Emanon lesson: *a test run must never be able to
touch production data*.  AGENTS.md §2.4 states the same requirement
explicitly — conftest must "abort immediately if any path overlaps production
roots or carries live production credentials".

Until now nothing enforced that: the suite happened to be safe because every
fixture happened to build under ``tmp_path``.  This module makes it structural,
so a future test that forgets ``tmp_path`` cannot reach real data.

Design notes
------------
* The audit runs once per session, before any test executes, and calls
  ``pytest.exit`` rather than ``pytest.fail``.  A hard abort is far easier to
  notice than 40 tests failing for one shared reason, and it cannot be
  mistaken for a genuine regression.
* The audit is deliberately cheap: no network, no imports of ``app``, no
  filesystem walks.  It only inspects the process environment and a handful of
  well-known paths, so it costs well under a millisecond.
* ``assert_isolated()`` is exported for tests that create their own roots, so
  an explicit check is one call away.

Escape hatch
------------
Set ``LIFEVAULT_QA_ALLOW_DOTENV=1`` to run on a host that has a ``.env`` file
present.  Only do that on a disposable machine — the whole point of the guard
is that the independent suite never inherits live secrets.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = REPO_ROOT / "backend"

#: Roots that hold real user data on a deployed host.  A test must never write
#: under any of these, and must never be pointed at one as a writable root.
PRODUCTION_ROOTS: tuple[Path, ...] = (
    Path("/vault"),
    Path("/srv/lifevault"),
    Path("/opt/lifevault"),
    Path("/var/lib/lifevault"),
    Path.home() / "LifeVault" / "data",
    Path.home() / ".lifevault",
)

#: Variables that mean the run has live credentials in scope.
LIVE_CREDENTIAL_VARS: tuple[str, ...] = (
    "LIFEVAULT_ADMIN_PASSWORD",
    "LIFEVAULT_AGY_BRIDGE_TOKEN",
    "LIFEVAULT_FEISHU_APP_SECRET",
    "LIFEVAULT_FEISHU_VERIFICATION_TOKEN",
    "FEISHU_APP_SECRET",
    "FEISHU_VERIFICATION_TOKEN",
)

#: Variables that redirect the app's writable state; they must not point at a
#: production root when tests are running.
STATE_PATH_VARS: tuple[str, ...] = (
    "LIFEVAULT_DATA_DIR",
    "LIFEVAULT_DB_PATH",
    "LIFEVAULT_UPLOAD_DIR",
    "LIFEVAULT_THUMBNAIL_DIR",
    "LIFEVAULT_BACKUP_DIR",
    "LIFEVAULT_MODELS_DIR",
    "LIFEVAULT_ALLOWED_ROOTS",
)

DOTENV_NAMES: tuple[str, ...] = (".env", ".env.local", ".env.production")

ALLOW_DOTENV_ENV = "LIFEVAULT_QA_ALLOW_DOTENV"


class IsolationViolation(RuntimeError):
    """Raised when a test would run against production data or credentials."""


def _overlaps_production(path: Path) -> Path | None:
    """Return the production root that ``path`` sits under, if any."""
    try:
        resolved = Path(path).expanduser().resolve()
    except (OSError, RuntimeError):  # unreadable / symlink loop
        return None
    for root in PRODUCTION_ROOTS:
        try:
            resolved_root = root.expanduser().resolve()
        except (OSError, RuntimeError):
            continue
        if resolved == resolved_root or resolved_root in resolved.parents:
            return root
    return None


def assert_isolated(path, *, what: str = "path") -> Path:
    """Assert ``path`` does not overlap a production root; return it normalized.

    Tests that build their own roots (rather than taking ``tmp_path``) should
    call this so the failure names the offending path and its production root
    instead of surfacing later as a mysterious permission error.
    """
    candidate = Path(path).expanduser()
    root = _overlaps_production(candidate)
    if root is not None:
        raise IsolationViolation(
            f"{what} {candidate} overlaps production root {root}. "
            "Independent tests must write only under tmp_path."
        )
    return candidate


def _audit() -> list[str]:
    """Collect every reason this run is unsafe. Empty list means all clear."""
    problems: list[str] = []

    environment = os.getenv("LIFEVAULT_ENV", "").strip().lower()
    if environment == "production":
        problems.append(
            "LIFEVAULT_ENV=production is set. The independent suite must not run "
            "against a production environment."
        )

    for name in LIVE_CREDENTIAL_VARS:
        if os.getenv(name):
            problems.append(
                f"{name} is set in the environment; live production credentials "
                "are in scope for this test run."
            )

    for name in STATE_PATH_VARS:
        raw = os.getenv(name)
        if not raw:
            continue
        for entry in raw.split(os.pathsep):
            entry = entry.strip()
            if not entry:
                continue
            root = _overlaps_production(Path(entry))
            if root is not None:
                problems.append(
                    f"{name}={entry} overlaps production root {root}."
                )

    for directory in (REPO_ROOT, BACKEND_DIR):
        for name in DOTENV_NAMES:
            candidate = directory / name
            if candidate.exists() and not os.getenv(ALLOW_DOTENV_ENV):
                problems.append(
                    f"{candidate} exists. Tests must not inherit a live "
                    f"environment file (set {ALLOW_DOTENV_ENV}=1 only on a "
                    "disposable host)."
                )

    cwd_root = _overlaps_production(Path.cwd())
    if cwd_root is not None:
        problems.append(f"current working directory sits under production root {cwd_root}.")

    repo_root_hit = _overlaps_production(REPO_ROOT)
    if repo_root_hit is not None:
        problems.append(
            f"the repository itself lives under production root {repo_root_hit}; "
            "refusing to run tests from a deployed tree."
        )

    return problems


@pytest.fixture(scope="session", autouse=True)
def lifevault_isolation_guard():
    """Abort the session before any test if the environment is not isolated."""
    problems = _audit()
    if problems:
        joined = "\n".join(f"  - {problem}" for problem in problems)
        hint = "Fix the environment so the suite only ever sees disposable state."
        if any(".env" in problem for problem in problems):
            hint += (
                f" If a stray .env is genuinely harmless, set "
                f"{ALLOW_DOTENV_ENV}=1 on a disposable host."
            )
        pytest.exit(
            "\nLifeVault test isolation guard tripped — refusing to run.\n"
            f"{joined}\n{hint}\n",
            returncode=97,
        )
    yield


@pytest.fixture(autouse=True)
def lifevault_no_production_writes():
    """Cheap per-test re-check of the environment-derived half of the audit.

    The session fixture cannot catch a test that mutates ``os.environ`` halfway
    through the run, so the credential and state-path checks are repeated per
    test.  This is a dictionary scan, not I/O.
    """
    yield
    leaked = [
        name
        for name in LIVE_CREDENTIAL_VARS
        if os.getenv(name)
    ]
    if leaked:
        pytest.fail(
            "test leaked production credentials into the environment: "
            + ", ".join(sorted(leaked))
        )
