# LifeVault v0.1.0 — REST API Contract (`/api/v1`)

All endpoints are prefixed with `/api/v1`. OpenAPI spec is served at `/api/v1/openapi.json` (and `/docs` in development).

## 1. Conventions

### Authentication & CSRF
- **Session Cookie**: `lv_session` (`HttpOnly`, `SameSite=Lax`, `Secure` when `LIFEVAULT_COOKIE_SECURE=true`).
- **CSRF Token**: Returned in `GET /api/v1/auth/me` and `POST /api/v1/auth/login` response body (`csrf_token`), also set in readable cookie `lv_csrf`. All mutating requests (`POST`, `PUT`, `PATCH`, `DELETE`) except `/auth/login` MUST include header `X-CSRF-Token`.
- All `/api/v1/*` endpoints except `GET /api/v1/health` and `POST /api/v1/auth/login` require an authenticated session (`401 Unauthorized` otherwise).

### Unified Error Envelope
```json
{
  "error": {
    "code": "PATH_OUTSIDE_ALLOWLIST",
    "message": "Requested path is outside authorized data source roots.",
    "details": {}
  }
}
```

### Standard Pagination Envelope
```json
{
  "items": [],
  "total": 42,
  "page": 1,
  "page_size": 25
}
```

---

## 2. Health & System
- `GET /api/v1/health` — Public health check.
  - Response `200`: `{ "status": "ok", "version": "0.1.0", "db": "ok", "fts5": true }`
- `GET /api/v1/stats` — Dashboard overview stats (authenticated).
  - Response `200`:
    ```json
    {
      "total_assets": 10,
      "indexed_assets": 10,
      "failed_assets": 0,
      "total_size_bytes": 12456,
      "active_jobs": 0,
      "by_category": { "documents": 3, "images": 1, "notes": 3, "code": 3, "other": 0 },
      "recent_added": [],
      "recent_accessed": [],
      "recent_jobs": []
    }
    ```

---

## 3. Authentication (`/api/v1/auth`)
- `POST /api/v1/auth/login` — Body: `{ "username": "admin", "password": "..." }`
  - Response `200`: `{ "user": { "username": "admin" }, "csrf_token": "..." }` + sets `lv_session` & `lv_csrf`.
- `POST /api/v1/auth/logout` — Invalidates session & clears cookies (`204`).
- `GET /api/v1/auth/me` — Returns `{ "user": { "username": "admin" }, "csrf_token": "..." }` or `401`.
- `POST /api/v1/auth/password` — Body: `{ "current_password": "...", "new_password": "..." }` (`204`).

---

## 4. Data Sources (`/api/v1/sources`)
- `GET /api/v1/sources` — List all data sources + `allowed_roots` list: `{ "items": [DataSource], "allowed_roots": ["/home/yang/LifeVault-Test"] }`.
- `POST /api/v1/sources` — Create data source.
  - Body: `{ "name": "Test Vault", "root_path": "/home/yang/LifeVault-Test", "exclude_patterns": ["*.tmp"], "watch_enabled": false }`
  - Validates `root_path` is an existing directory inside `LIFEVAULT_ALLOWED_ROOTS` (canonicalized, no symlink escape).
- `PATCH /api/v1/sources/{source_id}` — Update `name`, `enabled`, `exclude_patterns`, `watch_enabled`.
- `DELETE /api/v1/sources/{source_id}` — Removes data source & its indexed DB records/FTS entries (**never touches original files on disk**).
- `POST /api/v1/sources/{source_id}/scan` — Trigger scan job.
  - Body: `{ "mode": "incremental" | "full" }`
  - Response `202`: `IndexJob` object.
- `POST /api/v1/sources/{source_id}/check` — Consistency check (detects missing/modified files without mutating original files).

### `DataSource` Schema
```json
{
  "id": "uuid",
  "name": "Test Vault",
  "root_path": "/home/yang/LifeVault-Test",
  "enabled": true,
  "watch_enabled": false,
  "exclude_patterns": [],
  "asset_count": 10,
  "last_scanned_at": "2026-12-03T03:30:00Z",
  "created_at": "2026-12-03T03:25:00Z"
}
```

---

## 5. Assets (`/api/v1/assets`)
- `GET /api/v1/assets` — Paginated list.
  - Query params: `page=1`, `page_size=25`, `category` (`documents|images|notes|code|other`), `file_type`, `source_id`, `tag_ids` (comma-separated, AND semantics), `sort_by` (`name|modified_at|size_bytes|created_at`), `sort_order` (`asc|desc`).
- `GET /api/v1/assets/{asset_id}` — Detailed asset metadata, extracted content summary, EXIF/PDF page count, tags. Also records an `access_history` entry.
- `GET /api/v1/assets/{asset_id}/content` — Returns extracted text / Markdown / code content (safe UTF-8 JSON `{ "content": "...", "truncated": false, "page_count": 1, "extraction_status": "ok" | "no_text_extracted" | "failed" }`).
- `GET /api/v1/assets/{asset_id}/preview` — Streams authorized file bytes inline (PDF/image) with `X-Content-Type-Options: nosniff` after live `path_guard` verification.
- `GET /api/v1/assets/{asset_id}/thumbnail` — Returns cached WebP/PNG thumbnail for image assets (`404` for non-images).
- `GET /api/v1/assets/{asset_id}/download` — Downloads original file with `Content-Disposition: attachment` after live `path_guard` verification.
- `PUT /api/v1/assets/{asset_id}/tags` — Replace or set tags on asset: `{ "tag_ids": ["uuid1", "uuid2"] }`.
- `POST /api/v1/assets/batch/tags` — Batch add/remove tag: `{ "asset_ids": [...], "tag_id": "uuid", "action": "add" | "remove" }`.

### `AssetSummary` Schema
```json
{
  "id": "uuid",
  "source_id": "uuid",
  "filename": "sample-engineering-note.md",
  "relative_path": "Documents/sample-engineering-note.md",
  "directory": "Documents",
  "extension": ".md",
  "mime_type": "text/markdown",
  "category": "documents",
  "size_bytes": 832,
  "sha256": "...",
  "modified_at": "2026-12-03T03:11:00Z",
  "index_status": "indexed",
  "extraction_status": "ok",
  "has_thumbnail": false,
  "tags": [{ "id": "uuid", "name": "Engineering", "color": "#5E6AD2" }]
}
```

---

## 6. Full-Text Search (`/api/v1/search`)
- `GET /api/v1/search`
  - Query params: `q` (required, trimmed), `category`, `file_type`, `source_id`, `tag_ids` (comma-separated), `date_from`, `date_to`, `page=1`, `page_size=20`.
  - Response `200`:
    ```json
    {
      "query": "电机",
      "tokens": ["电机"],
      "fallback_used": false,
      "took_ms": 4.2,
      "total": 4,
      "page": 1,
      "page_size": 20,
      "items": [
        {
          "asset": { "...": "AssetSummary" },
          "score": 1.42,
          "snippet": "...直流<mark>电机</mark>与无刷<mark>电机</mark>的 PWM 调速参数...",
          "matched_fields": ["filename", "content"],
          "matched_page": 1
        }
      ]
    }
    ```
  - **Security note**: `snippet` MUST HTML-escape all source text before inserting `<mark>...</mark>` tags so frontend never executes untrusted HTML.

---

## 7. Tags (`/api/v1/tags`)
- `GET /api/v1/tags` — List all tags with `asset_count`.
- `POST /api/v1/tags` — Create tag: `{ "name": "电机", "color": "#26B5CE" }`.
- `PATCH /api/v1/tags/{tag_id}` — Rename or recolor tag.
- `DELETE /api/v1/tags/{tag_id}` — Delete tag & associations (does not delete assets).

---

## 8. Index Jobs (`/api/v1/jobs`)
- `GET /api/v1/jobs` — Paginated list of index jobs (`status`, `source_id`, `page`, `page_size`).
- `GET /api/v1/jobs/{job_id}` — Single job detail.
- `POST /api/v1/jobs/{job_id}/cancel` — Cancel pending/running job.
- `POST /api/v1/jobs/{job_id}/retry` — Retry failed/cancelled job.

### `IndexJob` Schema
```json
{
  "id": "uuid",
  "source_id": "uuid",
  "source_name": "Test Vault",
  "mode": "incremental",
  "status": "pending | scanning | parsing | completed | failed | cancelled",
  "total_files": 10,
  "processed_files": 10,
  "succeeded_files": 10,
  "failed_files": 0,
  "error_message": null,
  "started_at": "2026-12-03T03:30:00Z",
  "finished_at": "2026-12-03T03:30:01Z",
  "created_at": "2026-12-03T03:29:59Z"
}
```

---

## 9. Settings (`/api/v1/settings`)
- `GET /api/v1/settings` — Returns non-sensitive runtime settings (theme default, allowed roots, max file size, indexer concurrency, app version).
- `PATCH /api/v1/settings` — Updates editable user preferences (`theme`, `default_view_mode`, `exclude_patterns_global`).
