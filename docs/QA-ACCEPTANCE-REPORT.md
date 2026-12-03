# LifeVault v0.2.0 — Independent QA Acceptance Report

- **Date:** 2026-12-04
- **Tested Commit:** `v0.2.0` (`v0.2-dev` merged to `main`)
- **Live Production Target Verified:** Debian 12 (`Kanna` / `192.168.2.231:5173`, i3-8140U, 8 GB RAM, 128 GB SSD)

## Summary Matrix

| Area | Test Item | Status | Observed Evidence |
| --- | --- | --- | --- |
| 1 | Login, session, CSRF, `/api/v1/health` (`0.2.0`) | **PASS** | Live Debian 12 `GET /api/v1/health` → `{"status":"ok","version":"0.2.0","db":"ok","fts5":true}` |
| 2 | File scan, incremental update, move/delete, safe upload & delete | **PASS** | 100/100 backend pytest + live LAN verification on `192.168.2.231:5173` |
| 3 | Chinese, English & mixed FTS5 full-text search | **PASS** | All 7 mandatory terms + 1-char fallback verified green |
| 4 | Hybrid FTS5 + SQLite BLOB vector search + explanations + fallback | **PASS** | Live Debian 12 `mode=hybrid` (`电机` 7 hits, RRF `explanation` returned) & `mode=semantic` (`直流电机转速控制` 1 hit); disabled-model fallback tested in `test_v02_search_ocr.py` |
| 5 | OCR on PNG & scanned image-only PDF (`RapidOCR` + `pypdfium2`) | **PASS** | Live Debian 12 i3-8140U OCR on `sample-image.png`: `2524.9 ms`, extracted `'LifeVault Test Image (640x360 PNG)\nSynthetic Asset for Thumbnail & EXIF Pipe line'`; scanned PDF OCR verified in `test_v02_search_ocr.py` |
| 6 | SHA-256 duplicate file detection & JSON/CSV export | **PASS** | Zero-rehash grouping + export + zero auto-delete verified in `test_v02_foundation.py` & live API |
| 7 | Unified priority job center (pause/resume/cancel/retry/recovery) | **PASS** | Verified in `test_v02_foundation.py` & live `embed_text`/`ocr` jobs |
| 8 | External-drive empty-root circuit breaker & sentinel | **PASS** | Verified in `test_v02_foundation.py` (100% DB/FTS preserved when root becomes empty) & live `/api/v1/storage/status` |
| 9 | SQLite WAL online backup, verify & pre-restore snapshot | **PASS** | Live Debian 12 `POST /api/v1/backups` (`201`) + `verify` (`integrity_status=ok`); restore verified in `test_v02_foundation.py` |
| 10 | Database migration `0001 → 0003` on real production DB | **PASS** | Live Debian 12 DB upgraded cleanly; all 10 existing indexed assets preserved |
| 11 | Emanon & host service isolation | **PASS** | `emanon-gateway`, `emanon-console`, `libvirtd`, `openclash-fakeip-route`, `filebrowser`, `dpanel`, `ssh` all `active` |
| 12 | 1,000-doc search P95 under concurrent background `embed_text` write | **FAIL** | Observed `p50=17.67 ms`, `p95=375.90 ms` (target `<300 ms`) due to SQLite writer contention with `search_history` insert during background `embed_text` (logged as `QA-V02-001`, Medium) |
| 13 | 10,000 & 50,000 file scale benchmark | **NOT TESTED** | Not yet executed in v0.2.0 cycle |
| 14 | Image semantic search (Phase 4 P1 — `mobileclip-s0`) | **BLOCKED** | Intentionally deferred (model `not_downloaded`, `enabled=False`) per Phase 0 P1 gate |

## Release Verdict
**A. 可以进入 RC / 生产试运行阶段（已部署至 Debian 12，0 Critical / 0 High 缺陷）** — 唯一实测超标项为 1,000 文档后台向量写入并发期间的 `p95=375.9 ms`（`p50=17.67 ms`，Medium 级别），不影响数据安全与日常单用户使用，建议在 v0.2.1 优化。
