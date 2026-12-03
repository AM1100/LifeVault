# LifeVault v0.1.0 — Database Design (SQLite WAL + FTS5)

## 1. Engine Configuration (Mandatory Pragmas on Every Connection)
```sql
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA foreign_keys = ON;
PRAGMA busy_timeout = 5000;
PRAGMA temp_store = MEMORY;
```
Compatibility rule: Avoid SQLite 3.45+ only syntax so the schema runs identically on CachyOS (`3.54.1`) and Debian 12 containers (`3.40.x`).

## 2. Core Tables (10 Core Tables + `assets_fts` + `alembic_version`)

Exact schema inventory verified by reflection (`Alembic 0001_initial.py` == SQLAlchemy ORM):
- **10 core tables** (68 columns, 7 `ON DELETE CASCADE` FKs, 4 `UNIQUE` constraints, 5 explicit indexes): `users`, `sessions`, `data_sources`, `assets`, `asset_contents`, `tags`, `asset_tags`, `index_jobs`, `access_history`, `settings`
- **1 virtual table**: `assets_fts` (backed by 5 SQLite FTS5 internal shadow tables) + trigger `assets_fts_delete` (`AFTER DELETE ON assets`)
- **1 migration table**: `alembic_version` (12 logical tables / 17 physical tables in `PRAGMA table_list`)

### `users` (Single-admin v0.1 auth)
- `id` TEXT PK (UUID)
- `username` TEXT UNIQUE NOT NULL
- `password_hash` TEXT NOT NULL (Argon2id or PBKDF2-SHA256)
- `created_at` DATETIME NOT NULL
- `updated_at` DATETIME NOT NULL

### `sessions`
- `id` TEXT PK (random token hash)
- `user_id` TEXT NOT NULL REFERENCES `users(id)` ON DELETE CASCADE
- `csrf_token` TEXT NOT NULL
- `expires_at` DATETIME NOT NULL
- `created_at` DATETIME NOT NULL

### `data_sources`
- `id` TEXT PK (UUID)
- `name` TEXT NOT NULL
- `root_path` TEXT UNIQUE NOT NULL (canonical realpath)
- `enabled` BOOLEAN NOT NULL DEFAULT 1
- `watch_enabled` BOOLEAN NOT NULL DEFAULT 0
- `exclude_patterns_json` TEXT NOT NULL DEFAULT `'[]'`
- `last_scanned_at` DATETIME NULL
- `created_at` DATETIME NOT NULL
- `updated_at` DATETIME NOT NULL

### `assets`
- `id` TEXT PK (UUID)
- `source_id` TEXT NOT NULL REFERENCES `data_sources(id)` ON DELETE CASCADE
- `relative_path` TEXT NOT NULL
- `directory` TEXT NOT NULL
- `filename` TEXT NOT NULL
- `extension` TEXT NOT NULL
- `mime_type` TEXT NOT NULL
- `category` TEXT NOT NULL (`documents | images | notes | code | other`)
- `size_bytes` INTEGER NOT NULL
- `mtime_ns` INTEGER NOT NULL
- `modified_at` DATETIME NOT NULL
- `sha256` TEXT NOT NULL
- `index_status` TEXT NOT NULL (`pending | indexed | failed`)
- `extraction_status` TEXT NOT NULL (`ok | no_text_extracted | unsupported | failed`)
- `error_message` TEXT NULL
- `metadata_json` TEXT NOT NULL DEFAULT `'{}'` (EXIF, image dimensions, PDF page count)
- `thumbnail_path` TEXT NULL (relative to `LIFEVAULT_THUMBNAIL_DIR`)
- `created_at` DATETIME NOT NULL
- `updated_at` DATETIME NOT NULL
- **UNIQUE** (`source_id`, `relative_path`)
- **Indexes**: `idx_assets_source_id`, `idx_assets_sha256`, `idx_assets_category`, `idx_assets_modified_at`

### `asset_contents`
- `asset_id` TEXT PK REFERENCES `assets(id)` ON DELETE CASCADE
- `raw_text` TEXT NOT NULL DEFAULT `''` (original extracted text for preview & snippet)
- `segmented_text` TEXT NOT NULL DEFAULT `''` (`jieba` space-delimited tokens for FTS5)
- `pages_json` TEXT NULL (optional JSON array of `{ "page": 1, "text": "..." }` for PDF page location)
- `char_count` INTEGER NOT NULL DEFAULT 0
- `updated_at` DATETIME NOT NULL

### `assets_fts` (Virtual FTS5 Table)
```sql
CREATE VIRTUAL TABLE assets_fts USING fts5(
    asset_id UNINDEXED,
    filename_seg,
    path_seg,
    content_seg,
    tokenize = 'unicode61 remove_diacritics 2'
);
```
- **Consistency Rule**: Every insert/update/delete on `assets` or `asset_contents` MUST update `assets_fts` inside the same database transaction (delete old row by `asset_id`, then insert fresh tokenized row). Deleted or modified files must never leave stale FTS entries behind.

### `tags` & `asset_tags`
- `tags`: `id` TEXT PK, `name` TEXT UNIQUE NOT NULL, `color` TEXT NOT NULL DEFAULT `'#5E6AD2'`, `created_at` DATETIME NOT NULL
- `asset_tags`: `asset_id` TEXT NOT NULL REFERENCES `assets(id)` ON DELETE CASCADE, `tag_id` TEXT NOT NULL REFERENCES `tags(id)` ON DELETE CASCADE, PRIMARY KEY (`asset_id`, `tag_id`)

### `index_jobs`
- `id` TEXT PK (UUID)
- `source_id` TEXT NOT NULL REFERENCES `data_sources(id)` ON DELETE CASCADE
- `mode` TEXT NOT NULL (`incremental | full`)
- `status` TEXT NOT NULL (`pending | scanning | parsing | completed | failed | cancelled`)
- `total_files` INTEGER NOT NULL DEFAULT 0
- `processed_files` INTEGER NOT NULL DEFAULT 0
- `succeeded_files` INTEGER NOT NULL DEFAULT 0
- `failed_files` INTEGER NOT NULL DEFAULT 0
- `error_message` TEXT NULL
- `started_at` DATETIME NULL
- `finished_at` DATETIME NULL
- `created_at` DATETIME NOT NULL

### `access_history`
- `id` TEXT PK (UUID)
- `asset_id` TEXT NOT NULL REFERENCES `assets(id)` ON DELETE CASCADE
- `accessed_at` DATETIME NOT NULL
- Index: `idx_access_history_accessed_at`

### `settings`
- `key` TEXT PK
- `value_json` TEXT NOT NULL
- `updated_at` DATETIME NOT NULL

## 3. Migrations
Managed via **Alembic** (`backend/migrations/`). Initial migration creates all core tables plus `assets_fts`. App startup verifies schema readiness.

## 4. Proposed v0.3.0 Feishu migration

`0005_feishu_assistant.py` follows `0004_agy_organize`. The upgrade creates the three tables and their indexes below. Existing tables, FTS entries, and preferences are preserved. New preferences use the existing `settings` key/value table. Mirror the migration in `backend/app/models/tables.py` and check against a migrated SQLite 3.40 database with `alembic check`. All timestamps use the existing UTC convention and serialize as ISO 8601 UTC.

### `feishu_events`

Durable inbox and deduplication ledger for `im.message.receive_v1`.

| Column | SQLite type | Constraints and purpose |
| --- | --- | --- |
| `id` | TEXT | Primary key, local UUID |
| `event_id` | TEXT | Nullable, unique Feishu envelope ID |
| `message_id` | TEXT | Nullable, unique inbound Feishu message ID |
| `chat_id`, `open_id` | TEXT | Required authenticated sender coordinates |
| `message_type` | TEXT | Required, one of `text`, `image`, `file` |
| `payload_json` | TEXT | Nullable, normalized text or media key/filename plus optional quoted reply ID. Valid JSON up to 16 KiB in UTF-8. Purge after the primary action has been applied or the payload expires |
| `status` | TEXT | Required, default `queued`. Allowed values `queued`, `processing`, `retry_wait`, `completed`, `failed`, `needs_review` |
| `attempt_count` | INTEGER | Required, default 0, non-negative |
| `next_attempt_at`, `lease_until` | DATETIME | Nullable retry and recovery timestamps |
| `effect_state` | TEXT | Required, default `none`. Allowed values `none`, `prepared`, `applied`, `replying`, `replied` |
| `effect_ref_json` | TEXT | Nullable JSON. Minimal references for recovery, such as a local asset ID, guarded move/apply operation marker, deterministic reply UUID, per-kind outbound message IDs/checkpoints, or temporary scan correlation. Exclude message bodies and resource keys |
| `error_code` | TEXT | Nullable internal error code from a fixed vocabulary |
| `received_at`, `updated_at` | DATETIME | Required |
| `finished_at` | DATETIME | Nullable |

Require at least one of `event_id` and `message_id`. File and image rows require `message_id` for resource lookup. Keep a separate unique constraint on each nullable ID so receiving the same message in a new envelope or receiving the same envelope twice is a no-op. If both IDs already map to different rows, suppress processing and record only a redacted protocol-error counter. Use indexes on `(status, next_attempt_at, received_at, id)` for dispatch, `(status, lease_until)` for recovery, and `(finished_at)` for retention. Claims and state changes happen in short SQLite transactions. Review click events separately if ever added, because multiple legitimate interactions can share a card message ID.

Set a 24-hour payload lifetime and scrub raw input payloads as soon as the primary action is applied, and scrub transient effect references on terminal transition. Keep terminal dedup IDs for 30 days. Reject stale retries outside the accepted event-age window before inserting them. Preserve ambiguous-effect markers long enough to review them under the same retention window.

### `feishu_sessions`

| Column | SQLite type | Constraints and purpose |
| --- | --- | --- |
| `chat_id` | TEXT | Primary key for an allowlisted private chat |
| `open_id` | TEXT | Required sender owner |
| `revision` | INTEGER | Required, default 0, non-negative. Compare-and-swap for session updates |
| `candidate_asset_ids_json` | TEXT | Required JSON array, default `[]`, up to nine asset UUIDs ordered by displayed slot |
| `candidate_reply_message_id` | TEXT | Nullable, outbound message ID associated with the displayed list |
| `candidates_expire_at` | DATETIME | Nullable, 15 minutes after the list was sent |
| `turn_summaries_json` | TEXT | Required JSON array, default `[]`, latest five service-generated summaries, up to 120 characters each |
| `pending_action_json` | TEXT | Nullable server-generated confirmation descriptor. Contains action type, asset reference, expected asset revision, session revision, and prompt reply ID if available |
| `pending_expires_at` | DATETIME | Nullable, 10 minutes after confirmation was offered |
| `last_archive_log_id` | TEXT | Nullable FK to `organize_logs.id`, ON DELETE SET NULL. Latest eligible archive initiated in this chat |
| `updated_at` | DATETIME | Required, indexed for idle cleanup |

Accept only the owning sender for an existing session. The numbered order is stable until the list expires or a new search replaces it. Resolve asset UUIDs against the live index and path policy before use. Scope pending confirmations and undo to the chat owner and invalidate superseded plans via the revision. `/new` clears candidates, summaries, pending actions, and the undo pointer in one transaction. Evict sessions after 24 hours idle. Turn summaries use action labels and outcome counts and omit message bodies and snippets.

### `feishu_audit_logs`

| Column | SQLite type | Constraints and purpose |
| --- | --- | --- |
| `id` | TEXT | Primary key, local UUID |
| `event_row_id` | TEXT | Nullable FK to `feishu_events.id`, ON DELETE SET NULL |
| `direction` | TEXT | Required, `inbound` or `outbound` |
| `chat_id`, `open_id` | TEXT | Required. REST returns masked identifiers |
| `message_type` | TEXT | Required, `text`, `image`, or `file` |
| `intent` | TEXT | Nullable known route label |
| `asset_id` | TEXT | Nullable FK to `assets.id`, ON DELETE SET NULL |
| `filename` | TEXT | Nullable sanitized basename for a verified asset, capped at 255 UTF-8 bytes |
| `status` | TEXT | Required, `accepted`, `completed`, `failed`, `rejected`, `fallback`, or `needs_review` |
| `error_message` | TEXT | Nullable fixed user-safe diagnostic, up to 240 characters |
| `created_at` | DATETIME | Required |

Index `(created_at, id)` for listing and retention, plus `(chat_id, created_at, id)` for internal diagnostics. Keep 30 days, purging in short batches. Persist only authorized-chat records. Credentials, provider headers, media keys, chat text, extracted text, and bridge prompts are excluded from audit rows. Full database backups can contain short-lived ingress payloads and audit metadata. Apply existing backup access and retention controls to them.

Pause Feishu dispatch before a database restore and wait for any in-flight effect to reach a checkpoint. After restore, clear all Feishu sessions and scrub and quarantine restored nonterminal rows so an old snapshot cannot resume sends or filesystem operations. Keep a separate private Feishu receive-time floor under the app data directory outside SQLite snapshots, set before reconnect on restore. Drop messages older than that floor using the upstream message creation time. If the floor cannot be persisted, keep dispatch paused. Preserve an effective disablement across restore even if the older snapshot had enabled Feishu. The existing SQLite maintenance lock is process-local.

### Non-secret Feishu runtime preferences

| `settings.key` | Default | Rule |
| --- | --- | --- |
| `feishu_enabled_override` | `null` | Boolean or null. `null` inherits `FEISHU_ENABLED`. The environment flag remains the deployment master switch |
| `auto_archive_reply` | `true` | Send a follow-up after the existing organizer commits a move. LifeVault's AI and archive preferences still govern whether a move happens |
| `save_text_as_note` | `false` | Permit explicitly requested plain-text note saves into the managed inbox |
| `max_return_file_mb` | `20` | Integer 1–30, in MiB. Lower file-specific and provider ceilings also apply |

Use an explicit repository allowlist and a typed PATCH schema. Credential and identity allowlist values stay in the process environment. See the [Feishu settings API](API.md#10-proposed-v030-feishu-admin-api) and [worker and bridge design](V0.3_BACKEND_BRIDGE_DESIGN.md).
