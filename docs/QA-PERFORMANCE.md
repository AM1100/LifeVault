# LifeVault v0.2.0 — Performance & Resource Report (Observed Only)

## 1. Live Production Host Measurements (Debian 12 / i3-8140U / 8 GB RAM / 128 GB SSD)
- **Container Memory (`docker stats --no-stream`)**:
  - `lifevault-backend` (post-index + post-RapidOCR): **`572.6 MiB / 1.5 GiB`** (37.28%, CPU `0.30%`)
  - `lifevault-frontend` (Nginx): **`4.42 MiB / 128 MiB`** (3.45%, CPU `0.00%`)
  - **Host RAM remaining available**: **`5.4 GiB / 7.6 GiB`** (Swap `0B`)
  - **Host SSD remaining**: **`97 GB / 116 GB`** (13% used)
- **Live RapidOCR Latency (Debian 12 i3-8140U, 2 ORT threads)**:
  - `sample-image.png` (640×360 PNG): **`2,524.9 ms`** end-to-end (including lazy subprocess spawn + PP-OCRv4 model load + inference + FTS5 update).
- **Live Text Embedding Job (9 text assets)**: completed in `< 1s`.

## 2. 1,000-Document Scale Benchmark (Dev Host, `test_perf_thousand_document_scale`)
- **Corpus:** 1,000 synthetic Markdown files
- **Full Scan + Index Time:** **`4.34 s`**
- **Search Latency (100 queries, default `mode=hybrid` during concurrent background `embed_text`):**
  - `p50`: **`17.67 ms`**
  - `p95`: **`375.90 ms`** (exceeded 300 ms budget due to SQLite write contention with `search_history` — see `QA-V02-001`)
- **Process RSS:** **`175.2 MB`**

## 3. Not Yet Tested
- **10,000-file and 50,000-file scale benchmarks**: **NOT TESTED** in v0.2.0 cycle.
- **24-hour soak test**: **NOT TESTED** in v0.2.0 cycle.
