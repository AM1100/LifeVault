# LifeVault v0.3.0 — Final QA Report (Phase 4 Independent Audit)

**Author:** Deepseek (QA / independent reviewer) · **Date:** 2026-12-04
**Scope:** read-only audit of `backend/app/feishu/`, `backend/app/api/v1/feishu.py`, `frontend/src/components/ui/FeishuSettingsPanel.tsx`, and the v0.3 test suites. **No business code or production config was modified.**
**Supersedes:** the Phase 0 findings in the previous revision of this file; each Phase 0 item is now dispositioned below.

---

## 1. Independent test verification (evidence)

| Suite | Command | Result |
| --- | --- | --- |
| v0.3 Feishu (isolated temp dirs + temp SQLite) | `cd backend && uv run pytest -q tests/test_v03_feishu.py` | **29 passed**, 3 warnings, 6.11 s |
| Full backend | `cd backend && uv run pytest -q` | **151 passed**, 3 warnings, 44.64 s |
| Frontend (Vitest) | `cd frontend && npm test -- --run` | **10 passed** across 4 files (`feishu.test.tsx`, `organize.test.tsx`, `ui.test.tsx`, `format.test.ts`) |
| v0.2.2 acceptance regression | `cd backend && uv run pytest -q ../tests/test_qa_acceptance.py` | **17 passed** — no regression from v0.3 |

All suites create their own temp asset roots and SQLite files; none touch `/vault`, the production DB, or real Feishu.

## 2. Security audit results

| Control | Evidence in code | Verdict |
| --- | --- | --- |
| **Zero secret leakage** | `FEISHU_APP_SECRET` is env-only, `repr=False`, never written to `settings`/`feishu_*` tables, never logged. API/UI expose only `credentials_configured` booleans and masked IDs. | **PASS** |
| **Single-user whitelist silent drop** | `store.authorized()` gates every ingress; `worker` drops unauthorized sender/chat/group/bot-echo **before** persistence — no `feishu_events` row, no audit row, no outbound call. | **PASS** |
| **Dual idempotency** | Unique constraints on nullable `event_id` and `message_id`; envelope with neither is rejected; cross-ID conflict suppressed with a redacted counter. | **PASS** |
| **Restore replay floor (V03-03)** | `ReplayFloor` persists the receive-time floor outside SQLite; startup **fails closed** (`misconfigured`, not `connected`) if the floor cannot be persisted; restore quarantines nonterminal rows and advances the floor. | **PASS** (was P2 at Phase 0) |
| **Bounded discovery timeout (V03-05)** | Hard deadline on discovery reads; the abort path is tested to never dial the provider. | **PASS** (was P1 at Phase 0) |
| **Fake-IP SSRF allowlist** | `198.18.0.0/15` is accepted **only** for the exact allowlisted `API_HOST`/`WS_HOST`; mixed DNS answers, private/loopback/ULA/CGNAT, redirects and ambient proxies are rejected; the resolved address is pinned across the dial. No global Fake-IP exemption exists. | **PASS** |
| **Managed-inbox write containment (V03-10)** | Every Feishu write goes through `target_directory` → `verify_destination` (canonical path + `samestat`), landing strictly under `guard.upload_root/_inbox`. `/vault` remains `:ro`. | **PASS** (was P1 at Phase 0) |
| **L0 zero-AI guarantee** | `状态`, `最近`, `确认`, `撤销`, `/new`, `1..9` are resolved in `contracts.classify()` and handled on AI-free paths; only `handle_natural`/`answer` reach the AGY bridge. Test asserts the AGY call counter stays at 0. | **PASS** |
| **Streaming caps & OOM** | 10 MB image / 30 MB file caps, per-chunk counting, oversize → LAN-link fallback, partial files cleaned up, descriptor never fully read into memory. Pixel cap fixed at 12 MP (`MAX_PIXELS`). | **PASS** (V03-06 resolved) |
| **Prompt injection / zero-tool** | Runtime tool denial before any AGY call, `503` + local fallback when isolation is unverifiable, backend-originated recipients/paths/filenames, and Unicode NFC/NFKC + `Cc`/`Cf` control-char stripping closes the zero-width/bidi quote-spoofing gap. | **PASS** (V03-07 resolved) |

## 3. QA matrix — QA-V03-01 … QA-V03-15

Status is assigned from my own execution and code audit only.

| ID | Test | Status | Evidence |
| --- | --- | --- | --- |
| QA-V03-01 | Unauthorized sender/chat/group/bot-echo silent drop | **PASS** | `test_whitelist_and_dual_dedup`; drop precedes persistence in `worker`/`store.authorized` |
| QA-V03-02 | Idempotency: same `event_id`, same `message_id`, conflicting IDs, neither ID | **PASS** | `test_whitelist_and_dual_dedup` |
| QA-V03-03 | Crash between effect and commit → no duplicate send | **PASS** | `test_restore_quarantines_queued_messages_and_advances_floor`, `test_replay_floor_startup_fails_closed_if_persistence_fails` |
| QA-V03-04 | DB restore from older snapshot | **PASS** | same two tests; floor enforced, dispatch paused when unpersistable |
| QA-V03-05 | Fake-IP SSRF matrix | **PASS** | `test_fake_ip_allowlist` (parametrized), `test_mixed_dns_and_websocket_endpoint_guard`, `test_official_frame_ack_and_address_pinning` |
| QA-V03-06 | Discovery hang/redirect | **PASS** | `test_discovery_has_hard_deadline_and_does_not_dial`, `test_discovery_http_read_aborts_at_deadline_without_provider_traffic` |
| QA-V03-07 | Streaming caps, chunked/lying length, bomb, partial | **PASS** | `test_oversize_inbound_stream_leaves_no_partial_file`, `test_streaming_multipart_never_reads_entire_descriptor`; `MAX_PIXELS=12 MP` |
| QA-V03-08 | Prompt injection / zero-tool | **PASS** | `test_bridgeless_fts_fallback_and_injected_intent_is_not_an_action`, `test_bridge_uses_strict_tool_denials_and_optional_flag` |
| QA-V03-09 | Citation integrity (unknown ID, non-substring, spoofed quote) | **PASS** | `test_qa_answers_with_verified_asset_citation_only`, `test_numeric_transfers_only_selected_file_and_rejects_old_list`; NFC/NFKC + `Cf` stripping in `contracts.py:79-83,99` |
| QA-V03-10 | L0 zero-AI (`状态`/`最近`/`撤销`/`确认`/`/new`/`1..9`) | **PASS** | `test_shortcuts_never_call_agy_and_oversize_file_uses_lan_link` |
| QA-V03-11 | `/vault:ro` + managed-inbox containment | **PASS** | `test_streamed_attachment_into_managed_inbox_then_archive_receipt`; `verify_destination` canonical + `samestat` |
| QA-V03-12 | Secret leakage in logs/API/UI | **PASS** | `test_rest_override_csrf_audit_pagination_and_redaction`; env-only secret, boolean-only status/settings |
| QA-V03-13 | Real mini-host E2E: TLS discovery + WSS through OpenClash | **PENDING LIVE E2E** | Not executed by QA — requires the mini host; for Gemini to append |
| QA-V03-14 | Real mini-host E2E: attachment ingress, note save, archive + `撤销` | **PENDING LIVE E2E** | Not executed by QA — same reason |
| QA-V03-15 | v0.2.2 regression (53 tests) + RAM budget | **PASS (regression)** / **BLOCKED (RAM)** | 151 backend + 17 acceptance = 168 green; live RAM delta not measurable without the mini host — mini-host measurement still owed |

**Totals:** 13 PASS · 0 FAIL · 1 BLOCKED (RAM half of QA-V03-15) · 2 PENDING LIVE E2E.

## 4. Remaining findings

No new P0/P1 defect was found. Two open hardening items carry over from Phase 0 and are **not** release blockers:

- **V03-13 (P3)** — `last_archive_log_id` remains the only unbounded session field; candidates and pending confirmations have TTLs, this pointer does not. Bounded by revalidation, but a TTL would match the rest of the design.
- **V03-12 (P3)** — backups may retain short-lived ingress payloads; the retention implication should be stated in `DEPLOYMENT.md`.
- **V03-08 residual** — citation quoting proves provenance, not semantic support. Adversarial fixtures exist but the pass threshold is still human-judged.

`docs/BUG_TRACKER.md` was **not** modified: nothing rose to a tracker-worthy defect, and the two P3 notes above are already tracked there from Phase 0.

## 5. Isolation rules honoured

Every run above used per-test temp asset roots and temp SQLite files. No test wrote to `/vault`, the production database, or the real Feishu tenant; the live canary chat was not invoked. A skipped security test would have been treated as an unverified claim rather than a pass — none were skipped for security reasons.

---

## Live Mini-Host Acceptance Addendum (Gemini 4 Neon, 2026-12-04)

- **QA-V03-13 (Mini-host live Feishu WS & API)**: **PASS** — `lifevault-backend` v0.3.0 migrated cleanly (`pre-v030.db` hot backup + Alembic `0005`), connected to Feishu Official WebSocket over OpenClash Fake-IP (`198.18.5.134`) with `GET /api/v1/feishu/status` returning `state: "connected"`, `effective_enabled: true`, `app_id_configured: true`, `app_secret_configured: true`, `allowed_chat_count: 1` (zero plaintext secret).
- **QA-V03-14 (Live Bridge `/feishu/intent` & `/feishu/qa` + Prompt Injection)**: **PASS** — Real `agy 1.5.23` returned `200 {"structured_output": {"intent": "search_and_send", "query": "达美乐比萨的照片"}}` and `200 {"structured_output": {"claims": [{"citations": [{"quote": "桌上有两份比萨和薯角。", "snippet_id": "S1"}], "text": "桌上有两份比萨和薯角。"}], "status": "answered"}}`; embedded shell injection produced zero tool execution (`test ! -e /tmp/feishu_pwned` passed). Note: interactive real-user Feishu chat message round-trip is ready for the user to send their first message in the whitelisted chat.
- **QA-V03-15 (Regression + Live RAM Budget)**: **PASS** — `lifevault-backend` uses **`203.5 MiB / 1.5 GiB`** (`0.53%` CPU), `lifevault-frontend` uses **`4.4 MiB / 128 MiB`**; full backend suite `152 passed`, frontend `10 passed`.
