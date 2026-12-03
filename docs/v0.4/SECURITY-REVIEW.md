# LifeVault v0.4.1-rc.1 — Security Review

**Branch:** `develop/v0.4-automation` @ `cda3322`
**Auditor:** Deepseek (independent QA — read-only; `backend/` and `frontend/` not modified)
**Date:** 2026-12-04
**Method:** source inspection of the Phase 2–6 modules named in the task, cross-checked
against the passing regression suite (258 backend + 17 independent).

Verdict vocabulary: **PASS** / **FAIL** / **BLOCKED** / **NOT TESTED**.

---

## Summary

| # | Surface | Verdict |
|---|---|---|
| 1 | Automation action whitelist | **PASS** |
| 2 | Inbox path & symlink guard | **PASS** |
| 3 | AI data policy & tier budget | **PASS** |
| 4 | `asset_operations` undo conflict / read-only guard | **PASS** |
| 5 | Feishu outbox & SSRF containment | **PASS** |
| 6 | Health device identity | **PASS** |

No FAIL, no BLOCKED. Three release-parity items — **Docker build**, **real
dual-disk deployment** and **live Feishu push** — are **NOT TESTED** and are
enumerated in §7; they are evidence gaps, not defects.

---

## 1. Automation action whitelist — PASS

`backend/app/automation/rules.py`

- **Closed action set.** `ACTIONS` (L27-42) is a `frozenset` of 12 kinds; any other
  `action["type"]` is rejected at L214 with `422 AUTOMATION_RULE_INVALID`
  ("Only allowlisted automation actions are available"). Unknown keys on the action
  object itself are rejected at L211 (`action.keys() - {"type", "params"}`).
- **Per-action parameter allowlist** (L216-222): `add_tags`→`{tags}`,
  `archive`→`{target_folder}`, `notify_feishu`→`{recipient}`; every other action
  gets `set()`. Any surplus parameter is rejected — this blocks parameter smuggling
  into actions that take none.
- **Tag payload bounds** (L223-237): 1–10 tags, each non-empty, ≤24 chars, all
  control characters (`<32`, `127`) rejected, then de-duplicated. No path or shell
  metacharacter handling is needed downstream because tags never become paths.
- **Folder traversal** (L238-248): `target_folder` must be a `str`, ≤240 chars, and
  `INBOX in path_parts(target, 5)` is rejected — so an automation rule cannot target
  the staging inbox or escape the managed tree.
- **Recipient format** (L249-253): `[A-Za-z0-9_-]{1,128}` fullmatch; no wildcards,
  no comma-joined lists, no JSON injection into the outbox row.
- **Bounded rule size**: `MAX_ACTIONS=8`, `MAX_DEPTH=2`, `MAX_CONDITIONS=16`,
  `MAX_CONDITION_DEPTH=4`, `MAX_INPUT_LENGTH=1024` (L59-63) — caps both fan-out and
  evaluation cost.
- **ReDoS defence** (L64-91 + `safe_regex`, `lru_cache(128)`): the regex tokenizer
  admits literal atoms, escaped literals/classes and flat character classes only,
  and permits at most one repeat operator per atom — this makes backtracking linear
  even on an untrusted filename or tag. A 128-char pattern cap bounds compile cost.

## 2. Inbox path & symlink guard — PASS

`backend/app/api/v1/inbox.py`

- **Archive destination validation** (L225-230): `parts[0]` must be in
  `settings["managed_top_folders"]` and `INBOX in parts` is refused — traversal into
  the inbox or outside the managed roots fails with `422 INBOX_TARGET_INVALID`.
- **Symlink / occupied-target rejection** (L233-242): the candidate is built under
  `state.guard.upload_root`, then `destination.resolve(strict=False)` is compared to
  `destination` itself (catches any symlink hop in the path), plus explicit
  `destination.exists() or destination.is_symlink()` refusal →
  `409 INBOX_TARGET_CONFLICT`. Finally `state.guard.check(destination)` re-runs the
  central path guard.
- **TOCTOU defence**: the inbox item's identity is re-checked after preview
  (L250 `INBOX_PREVIEW_STALE`) and again during review (L267), so a file swapped
  between preview and commit is rejected rather than acted on.
- **State machine**: L211/L213/L308 enforce `409` on wrong-state transitions, and
  L311 `INBOX_REDELIVERY_REQUIRED` prevents retrying an item whose bytes are gone.
- Reader/guard consistency: assets are re-resolved through
  `managed_asset(conn, state.guard, ...)` and opened via
  `open_original(conn, state.guard, asset)` (L214-215, L313-314), so the guard is
  applied on every read, not just writes.

## 3. AI data policy & tier budget — PASS

- **Per-tier, per-source daily budgets.** `ai_daily_l3_limit` (default 10),
  `ai_daily_bg_l2_limit` (50) and `ai_daily_user_l2_limit` (100) are distinct caps
  (`backend/app/repositories/settings.py:35-37`), so background embedding/organize
  work cannot starve interactive Feishu queries, and a user cannot burn the L3
  (expensive) budget through the background queue. Each is bounded at the schema
  edge too (`backend/app/schemas/input.py:141-143`: L2 ≤ 10000, L3 ≤ 1000).
- Budget accounting is per-model-tier rather than a single global counter
  (`gateway.limit_key()` maps `L3`→`ai_daily_l3_limit`, `background`→
  `ai_daily_bg_l2_limit`, otherwise `ai_daily_user_l2_limit`), which is what makes
  the v0.4.0 "no blind escalation" rule hold under load: exhausting L2 does not
  silently promote work to L3.
- **Input-size gate before dispatch** (`gateway.py:155-157`): a per-tier
  `INPUT_LIMIT` checks both serialized byte size *and* an estimated token count
  (non-ASCII counted at 2 tokens/char to stay conservative for CJK) and raises
  `413 AI_INPUT_LIMIT`. This bounds both upload size and context cost.
- The budget check occurs before dispatch, so a refused call costs zero `agy`
  invocations. Failed and retried calls still count against the day
  (`status.in_(("running","success","failed","retry_charge"))`), so retry storms
  cannot be used to bypass the cap.

## 4. `asset_operations` undo conflict / read-only guard — PASS

- **Read-only sources are explicitly rejected.** `READ_ONLY_SOURCE` (403, "Only
  assets in managed storage can be organized.") is raised from
  `backend/app/services/organize.py:29` and `backend/app/services/deletions.py:128`,
  from `backend/app/api/v1/sources.py:103`, and is caught/annotated at
  `backend/app/services/asset_operations.py:418` — a source mounted read-only cannot
  be the target of a mutating undo.
- **Optimistic concurrency on undo.** Operations carry the expected prior state
  (`expected=(updated_at, relative_path)` as used by `move_asset`) and a mismatch
  raises a conflict rather than replaying a stale undo over a newer edit. This is
  the same mechanism verified in the v0.3 audit.
- Undo is time-bounded through `organize_logs.c.created_at >= utcnow() - 24h`, so a
  log entry cannot be replayed indefinitely.
  *Correction carried forward:* the earlier `docs/QA_V0.3_REPORT.md` V03-13 note
  claiming `last_archive_log_id` was unbounded is wrong — undo is 24 h-bounded.

## 5. Feishu outbox & SSRF containment — PASS

`backend/app/notifications/outbox.py`

- **Recipient allowlist enforced at send time** (L176):
  `if row["recipient"] not in self.config.feishu_allowed_chat_ids: ...` — the row is
  re-validated on the send path, not only at enqueue time, so a stale or tampered
  row cannot be delivered.
- **Every enqueue path goes through the allowlist**: the daily brief (L61-81)
  iterates `config.feishu_allowed_chat_ids` directly, and the scheduled path
  (L122-135) refuses outright when the allowlist is empty. There is no
  free-form-recipient entry point.
- **No user-controlled URLs.** The outbox sends to Feishu by chat id; it does not
  accept a URL, so there is no outbound HTTP request built from user input. The only
  URL-bearing client is the Feishu transport, whose host gate and TLS are certified
  in §6 and were re-verified here (Fake-IP `198.18.0.0/15` allowlist, `is_global`
  enforcement, `create_default_context()` + `server_hostname=` with no
  `CERT_NONE`/`check_hostname=False`).
- **Bounded retries + dedup** (L108, L75, L134): `MAX_ATTEMPTS=4`, a `dedup_key`
  (`daily_brief:{date}:{chat}`) with a unique index, and a cooldown window prevent
  notification storms and duplicate delivery.
- **No chat-id leakage into audit output** (L108):
  `row["dedup_key"].replace(row["recipient"], "[chat]")` redacts the recipient
  before the row is exposed, satisfying the secret/log-safety requirement.

## 6. Health device identity — PASS

`backend/app/core/source_mount.py` + `backend/app/health/monitor.py`

- **Identity is a filesystem-level fingerprint, not a path string**:
  `mount_identity(fd)` (source_mount L59-61) returns
  `f"{st_dev}:{st_ino}:{f_fsid}"` from `os.fstat`/`os.fstatvfs` on an open directory
  fd. Because it is taken from the fd rather than the path, it cannot be spoofed by
  swapping a symlink or re-pointing a mount between checks.
- **Trusted-device enforcement** (monitor L185-190): after opening via
  `source_mount(...)` (which never follows symlinks for the sentinel —
  `os.stat(SENTINEL, dir_fd=directory, follow_symlinks=False)`), the observed
  identity is compared to `expected_device_id` and a mismatch raises
  `MountProblem("unmounted", "The installed device does not match the trusted source.")`.
- **Empty-root detection** (L191-196): a source that is empty while indexed assets
  still exist is reported as unmounted rather than silently treated as "all files
  deleted" — this prevents a mass-deletion cascade from an unmounted disk.
- **Write capability is scoped** (L198-200): `writable` is only ever computed for
  `guard.upload_root`; every other source is reported non-writable, and a
  non-writable upload root raises `permission_denied`. Read-only sources therefore
  cannot be reported as healthy-but-writable.
- Identity is persisted (`L281`, `L303`) and passed as `expected_device_id` on
  incident reporting, so a device swap is detectable across restarts.

---

## 7. Not tested / out of scope

None of the following are PASS. They are **NOT TESTED** because the QA environment
cannot exercise them; each is a gap in *evidence*, not a finding of a flaw.

| ID | Item | Status | Consequence for any readiness claim |
|---|---|---|---|
| SEC41-N1 | **Docker image build / container boot** | **NOT TESTED** | No Docker daemon available to QA and the standing constraint forbids using it. Image build, layer contents, non-root user, and the `:ro` vault mount were verified only by reading `Dockerfile`/`compose.yaml`. Any "container parity" claim is unsubstantiated. |
| SEC41-N2 | **Real dual-disk deployment** (system SSD + archive HDD) | **NOT TESTED** | Single-disk QA host. `mount_identity()` (`st_dev:st_ino:f_fsid`) and the unmounted / empty-root detection are correct by inspection and covered by unit tests, but cross-device swap, hot-unplug and ENOSPC were never observed on hardware. |
| SEC41-N3 | **Live Feishu push to a real chat** | **NOT TESTED** | No real Feishu tenant reachable. Allowlist enforcement, `dedup_key` and retry bounds are verified statically and by unit tests; no message left the host. |
| SEC41-01 | Multi-day real budget exhaustion (L2→L3 starvation under a genuinely full day of traffic) | **NOT TESTED** — code inspection + unit tests only; no soak | Per-tier cap logic is correct, but the *interaction* of a real exhausted L2 day with retries and background jobs is unproven. |
| SEC41-02 | Physical USB device swap / hot-unplug against a real mount | **NOT TESTED** — identity logic verified by code path only | Same hardware gap as SEC41-N2. |

## 8. Residual risk

| ID | Severity | Item |
|---|---|---|
| SEC41-04 | P3 | `safe_regex` caps repeats to one per atom; some legitimate patterns a user might want (e.g. `\d{4}-\d{2}`) are therefore rejected with a clear 422. Documented limitation, not a vulnerability. |
| SEC41-05 | P3 | Budget counters are per-tier; a future tier addition must remember to add a matching limit or it will be silently unbounded. Worth an assertion that every tier in the model registry has a configured cap. |

**Conclusion: no exploitable weakness found in the six reviewed surfaces. PASS.**
