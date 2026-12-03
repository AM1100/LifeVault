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
