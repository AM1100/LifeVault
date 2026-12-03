# LifeVault v0.2.0 — QA Issues Tracker

| ID | Severity | Status | Summary | Evidence & Repro | Recommended Fix |
| --- | --- | --- | --- | --- | --- |
| QA-V02-001 | **Medium** | OPEN | Under 1,000-file concurrent background `embed_text` indexing, hybrid search `p95` spiked to `375.90 ms` (target `<300 ms`), though `p50` remained `17.67 ms` and RSS stayed `175.2 MB`. | `cd backend && uv run pytest ../tests/test_qa_acceptance.py -k test_perf_thousand_document_scale` → `p50=17.67 ms, p95=375.90 ms`. Root cause: `GET /api/v1/search` writes `search_history` synchronously on SQLite while background `embed_text` holds WAL write commits. | Batch/async-queue `search_history` writes or skip history write when `busy_timeout` contends; cache in-memory float32 matrix per model version. |
| QA-V02-002 | **Low** | OPEN | `mobileclip-s0` image semantic search (P1) is registered in `ai_models` (`not_downloaded`) but inference adapter is deferred to v0.2.1. | `GET /api/v1/models` shows `mobileclip-s0` `enabled=False`. | Implement optional ONNX CLIP adapter in v0.2.1 after i3-8140U memory benchmark. |

**Critical:** 0 · **High:** 0 · **Medium:** 1 · **Low:** 1
