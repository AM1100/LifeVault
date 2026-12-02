# LifeVault Roadmap

## v0.1.0 (Current) — Reliable Local-First Data Foundation
- Authorized local data sources & incremental indexing engine
- Extractors for PDF, Markdown, TXT, Images (+EXIF/thumbnails), Code
- SQLite WAL + FTS5 + `jieba` Chinese/English full-text search
- Tags, virtual categories, preview & authorized download
- Linear-inspired Dark/Light Web UI with keyboard shortcuts
- Admin auth, session/CSRF, path guard, Docker Compose deployment

## v0.2.0 (Planned) — Extended Formats & Smart Discovery
- Office extractors (`.docx`, `.pptx`, `.xlsx`) via unified `BaseExtractor`
- Optional OCR pipeline for scanned PDFs (`no_text_extracted` queue)
- Web clipping / bookmark archiving
- Audio & video metadata extraction

## v0.3.0+ (Future) — Optional Local Semantic Augmentation
- Opt-in local hybrid search (BM25 + lightweight embeddings)
- Automated encrypted backup snapshots
