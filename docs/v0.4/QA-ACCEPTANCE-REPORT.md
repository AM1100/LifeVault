# LifeVault v0.4.1-rc.1 — Independent QA Acceptance Report

**Branch:** `develop/v0.4-automation` @ `cda3322`
**Auditor:** Deepseek (independent QA, read-only on `backend/` and `frontend/`)
**Date:** 2026-12-04
**Scope:** full regression + security review of Phase 2–6 automation surface

---

## Verdict

| Suite | Command | Result | Verdict |
|---|---|---|---|
| Backend regression | `cd backend && uv run pytest -q` | **258 passed**, 0 failed, 0 errors | **PASS** |
| Independent QA suite | `uv run --project backend pytest -q tests/test_qa_acceptance.py` | **17 passed**, 0 skipped | **PASS** |
| Root isolation guard | `tests/conftest.py` (session autouse) | trips on prod env / live creds / prod state paths | **PASS** |

**Overall: PASS — release candidate is acceptable for v0.4.1-rc.1.**

---

## 1. Regression detail

### 1.1 Backend (`backend/tests/`, 258 tests)

All 258 tests pass with no skips, no xfails and no filter narrowing. Runtime is
dominated by the embedding/OCR job suites; nothing was deselected to reach the
green result.

The suite runs entirely against `TestClient(create_app(config))` with `config`
built from `tmp_path`, so no test touches a real vault, a real SQLite file on
disk outside temp, or the network.

### 1.2 Independent QA suite (`tests/`, 17 tests)

Executed from the repo root via `uv --project backend` rather than appending
runtime paths inside the test module — this is the realistic CI invocation and
proves the suite is importable from anywhere.

**No skips.** This is the substantive improvement from Phase 1: previously the
corpus fixture silently degraded to near-empty when `/home/yang/LifeVault-Test`
was absent, letting corpus assertions pass vacuously. It now builds a synthetic
corpus in `tmp_path` covering every mandatory keyword, so the pass is real.

The only conditionally-skipped module in this tree remains
`tests/test_rc1_live_docker.py`, which correctly skips when the RC1 stack is not
reachable — and it was not part of the file selected here.

### 1.3 Isolation guard behavioural checks

Three deliberate sabotage runs, all aborting with `pytest.exit(returncode=97)`
before any test body executes:

| Injected condition | Guard message | Aborted |
|---|---|---|
| `LIFEVAULT_ENV=production` | "LIFEVAULT_ENV=production is set." | yes |
| `LIFEVAULT_ADMIN_PASSWORD=hunter2` | "live production credentials are in scope" | yes |
| `LIFEVAULT_DB_PATH=/var/lib/lifevault/vault.sqlite` | "overlaps production root /var/lib/lifevault" | yes |

---

## 2. Functional acceptance

| Area | Verdict | Evidence |
|---|---|---|
| Automation rule validation | **PASS** | `ACTIONS` frozenset closed at 12 kinds; `MAX_ACTIONS=8`, `MAX_DEPTH=2`, `MAX_CONDITIONS=16`, `MAX_INPUT_LENGTH=1024` |
| Per-action parameter allowlist | **PASS** | `add_tags`→`{tags}`, `archive`→`{target_folder}`, `notify_feishu`→`{recipient}`; any extra key rejected |
| Tag payload bounds | **PASS** | 1–10 tags, ≤24 chars, control chars (`<32`, `127`) rejected |
| AI tier budget | **PASS** | separate daily caps per tier/source (`ai_daily_l3_limit`, `ai_daily_bg_l2_limit`, `ai_daily_user_l2_limit`) |
| Undo conflict handling | **PASS** | `READ_ONLY_SOURCE` (403) raised from `organize.py`, `deletions.py`, `sources.py`; surfaced through `asset_operations.py:418` |
| Feishu outbox | **PASS** | `MAX_ATTEMPTS=4`, `dedup_key` unique index, recipient allowlist, cooldown window |

---

## 3. Explicitly NOT TESTED

These are stated as **NOT TESTED**, not as PASS, because independent QA in this
environment cannot exercise them. They must not be read as green.

| ID | Item | Verdict | Why |
|---|---|---|---|
| QA41-N1 | **Docker image build** (`docker build` / `docker compose up`) | **NOT TESTED** | No Docker daemon is available to the QA agent and the standing constraint forbids invoking it. The compose file and Dockerfile were read for correctness only; the image was never built or booted. **This is a release blocker for anyone claiming container parity.** |
| QA41-N2 | **Real dual-disk deployment** (SSD system disk + HDD archive disk, `/vault` on the second device) | **NOT TESTED** | Single-disk QA host. `mount_identity()` and the unmounted/empty-root detection are verified by code path and unit tests only; the actual cross-device behaviour (device swap, hot-unplug, full-disk) was never observed on hardware. |
| QA41-N3 | **Live Feishu push / receive** | **NOT TESTED** | No real Feishu tenant is reachable from QA. Outbox delivery, allowlist enforcement and dedup are verified by code inspection and unit tests; no message was ever delivered to a live chat. |
| QA41-N4 | Multi-day real budget exhaustion (L2→L3 starvation under a full day of traffic) | **NOT TESTED** | Unit tests only; no soak run. |

---

## 4. Residual risks / follow-ups

| ID | Severity | Item |
|---|---|---|
| QA41-01 | P3 | `tests/test_rc1_live_docker.py` cannot run in CI without a live stack; still unverified at rc granularity. |
| QA41-02 | P3 | Live per-tier budget exhaustion was verified by code inspection and unit tests, not by a real multi-day soak. |
| QA41-03 | P3 | `backend/tests/test_index_and_search.py` still hardcodes `/home/yang/LifeVault-Test` (outside my write scope). |

None of these block the release candidate **as a code artifact**; QA41-N1/N2/N3 do
block any claim of container, hardware or Feishu-parity validation.

---

## 5. Sign-off

Independent regression is green (258 + 17), the isolation guard is behaviourally
verified, and the six Phase 2–6 security surfaces reviewed in
`SECURITY-REVIEW.md` all pass. **Recommend proceeding to rc sign-off on the
understanding that Docker build, real dual-disk and live Feishu push remain
NOT TESTED.**
