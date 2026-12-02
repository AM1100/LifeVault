# LifeVault v0.1.0 — Product Specification

## 1. Vision & Positioning
**LifeVault** (*Your digital life, in your hands.*) is a local-first, privacy-first, lightweight personal digital asset management system. Users do not need to remember exact filenames or folder hierarchies — they describe or search for keywords inside their documents, notes, code, or photos to locate assets instantly.

## 2. Target Hardware & Constraints
- **Development Host**: CachyOS Linux, x86_64, Python 3.12 (via `uv`), Node.js, Zed.
- **Target Deployment Host**: Debian 12, Intel Core i3-8140U (2C/4T), 8GB RAM, 128GB SSD, Docker Compose, LAN access.
- **Isolation**: Completely independent from any existing host services (including Emanon).

## 3. Scope of v0.1.0
### Included
1. **Authorized Data Sources**: Add/remove/enable/disable local directories within configured allowlist roots, custom exclusion rules, manual & incremental scan, consistency checks.
2. **Incremental Indexing Engine**: Detect add/modify/delete/move, SHA-256 hashing, non-blocking background jobs, error isolation, Watchdog optional monitoring.
3. **Format Extractors**: PDF (`pypdf`, page-aware text), TXT, Markdown, Images (`JPG/JPEG/PNG/WebP` + EXIF + thumbnails), Code (`py`, `c`, `cpp`, `js`, `ts`, `json`). Unified `BaseExtractor` interface for future formats.
4. **Chinese & English Full-Text Search**: SQLite FTS5 + `jieba` segmentation, 2-char Chinese keyword support (`电机`, `极限`, `列表`), 1-char fallback, filters (type, tag, source, date), pagination, snippets, keyword highlighting.
5. **Virtual Categories & Tags**: CRUD tags, multi-tag assignment & filtering, virtual asset categories (Documents, Images, Notes, Code, Other) without modifying original files.
6. **File Preview & Authorized Download**: Image, PDF, XSS-safe Markdown, TXT, syntax-highlighted Code preview, and original file download with live path re-validation.
7. **Index Job Observability**: Job states (`pending`, `scanning`, `parsing`, `completed`, `failed`, `cancelled`), counts, error messages, timestamps, retry & restart recovery.
8. **Linear-Inspired Web UI**: Dark & Light themes, collapsible sidebar, `Ctrl+K` command/search palette, compact list & image grid views.
9. **Security & Docker Compose**: Admin login, session + CSRF, path traversal & symlink defense, sensitive file exclusions, non-root Docker Compose with `:ro` asset mounts.

### Explicitly Out of Scope for v0.1.0
- Vector/embedding search, OCR for scanned PDFs (must be explicitly flagged as `no_text_extracted`), AI chat, multi-device sync, knowledge graph.
