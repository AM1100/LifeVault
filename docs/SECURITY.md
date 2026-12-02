# LifeVault v0.1.0 — Security Architecture & Controls

Security is **P0** in LifeVault.

## 1. Threat Model & Non-Negotiables
- Local-first single-admin deployment on LAN (Debian 12) + local developer workstation (CachyOS).
- Original user files must NEVER be modified, renamed, or deleted by LifeVault.
- No sensitive host files (SSH keys, `.env`, browser profiles, password managers, Emanon credentials) may ever be indexed or served.

## 2. Authentication & Session Controls
1. **Password Hashing**: PBKDF2-SHA256 (≥ 390,000 iterations, stdlib `hashlib.pbkdf2_hmac` + per-user 16-byte salt) or Argon2id (`argon2-cffi`), verified with constant-time `hmac.compare_digest`.
2. **Session Management**: Server-side session tokens stored as SHA-256 hashes in `sessions` table; raw random token (`secrets.token_urlsafe(32)`) sent only in `HttpOnly`, `SameSite=Lax` cookie `lv_session`.
3. **CSRF Protection**: Synchronizer token stored per session, returned on `/auth/login` and `/auth/me`, required in `X-CSRF-Token` header on all `POST`/`PUT`/`PATCH`/`DELETE` routes (except `/auth/login`).
4. **Login Rate Limiting**: Simple in-memory sliding window limiter on `/api/v1/auth/login` (e.g., max 10 attempts / 5 min per IP) to prevent brute-force on LAN.

## 3. Filesystem Authorization (`app/core/path_guard.py`)
Every filesystem operation (source registration, scan, extract, preview, thumbnail, download) passes through `path_guard`:
1. Reject null bytes (`\x00`), relative traversal (`..`), and non-existent paths.
2. Resolve canonical path via `os.path.realpath(path)`.
3. Verify canonical path is strictly inside one of the configured `LIFEVAULT_ALLOWED_ROOTS` (using `Path.is_relative_to`, never naive string prefix!).
4. For asset preview/download: re-verify that the asset's `DataSource` is enabled AND the resolved file path is inside `data_source.root_path` AND is a regular file (never follow symlinks escaping the root).
5. **Default Sensitive Exclusion List** (always enforced, cannot be disabled via UI):
   - Directories: `.git`, `.ssh`, `.gnupg`, `node_modules`, `.venv`, `venv`, `__pycache__`, `.cache`, `cache`, `.config/google-chrome`, `.config/chromium`, `.mozilla`
   - Files / patterns: `.env`, `.env.*`, `id_rsa*`, `id_ed25519*`, `*.pem`, `*.key`, `*.p12`, `*.kdbx`, `*credentials*`, `*secret*`, `*token*.json`, `.netrc`, `.npmrc`, `.pypirc`

## 4. Web & Database Security
- **SQL Injection**: 100% SQLAlchemy ORM / bound parameters; FTS5 `MATCH` queries sanitize user input into safe quoted terms before binding.
- **XSS**: Markdown preview rendered strictly without raw HTML execution (sanitize or disable HTML pass-through in frontend Markdown renderer); search snippets HTML-escape text before inserting `<mark>` tags.
- **Response Headers**: `X-Content-Type-Options: nosniff`, `X-Frame-Options: SAMEORIGIN`, `Referrer-Policy: strict-origin-when-cross-origin`.
- **Resource Limits**: Enforce `LIFEVAULT_MAX_FILE_SIZE_MB` and `LIFEVAULT_PARSE_TIMEOUT_SECONDS` per file; isolate extractor exceptions so one malformed/corrupt file never crashes the worker or API.
- **Log Redaction**: Never log passwords, session cookies, CSRF tokens, or full private file contents.
