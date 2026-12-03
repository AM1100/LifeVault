# Changelog

All notable changes to LifeVault are documented in this file.

## [0.4.1-rc.1] - 2026-12-04 (Automation Release Candidate)

### Added
- **P0-1 基线加固与 Emanon 工程纪律固化**：更新 [AGENTS.md](AGENTS.md)，在 `backend/tests/conftest.py` 与根级 `tests/conftest.py` 增加启动期生产路径/凭据硬隔离守卫，`tests/test_qa_acceptance.py` 改为全合成隔离语料。
- **P0-2 Automation Engine**：Alembic `0007_v04_automation.py`（11 张新表 + 3 张增量扩列，纯增量兼容旧库）；13 触发器、声明式安全 AND/OR + 受限正则条件评估、12 动作白名单、不可变规则版本快照、冷却/配额/循环/深度护栏、确定性幂等、零副作用 Dry-run、8 条默认 `disabled/dry_run` 内置模板及 `/api/v1/automations/*`。
- **P0-3 Unified Inbox**：统一 `InboxIngestService` 接管 Web 上传、飞书文件/图片/备忘与可选 `LIFEVAULT_LOCAL_INBOX_DIR` 授权目录；流式分块校验容量/设备身份/SHA-256、无覆盖发布、重复内容标记保留不删除、启动孤立恢复及 `/api/v1/inbox/*`（含批量影响预览）。
- **P0-4 AI Gateway 预算/熔断/授权**：在 v0.4.0 Hydrogen 动态路由基础上新增单并发信号量、用户/后台原子日预算（`ai_admissions`，默认后台 L2 `50`/日、L3 `10`/日）、3 次故障 `300s` 熔断、`ai_data_policy`（`deny`/`metadata_only`/`snippet`/`explicit_once`）与敏感资料外发拦截。
- **P0-5 飞书主动通知与每日简报**：SQLite Transactional `notification_outbox`（去重、60 分钟冷却、静默时段 `23:00–08:00 Asia/Singapore` + CRITICAL 例外、指数退避、超时标 `DELIVERY_UNKNOWN` 不盲重投）、L0 每日资产简报（0 次 AI 调用，跨日去重）与 9 条新增 L0 快捷指令（`待处理`/`任务`/`失败`/`重复`/`磁盘`/`规则`/`简报`/`历史`/`帮助`）。
- **P0-6 可撤销资产操作与持久化审计**：`asset_operations` 状态机（`PLANNED..RECOVERY_REQUIRED..UNDONE`）、同盘与跨盘（复制→大小与 SHA-256→`fsync`→无覆盖发布→校验后退役托管源）、启动崩溃恢复、冲突校验安全撤销（`409 OPERATION_UNDO_CONFLICT`）、独立不级联删除的 `audit_events` 及 `/api/v1/activity`、`/api/v1/operations`。
- **P0-7 磁盘与任务健康监控**：挂载设备身份（`st_dev` + 哨兵，拒绝换盘误认）、磁盘与 inode 迟滞告警、`index_jobs` 心跳与带 fencing 租约回收、核心 `/api/v1/health` 与聚合 `/api/v1/health/overview` 状态分离。
- **Phase 7 Linear 前端**：新增 `AutomationsPage`、`ActivityPage`、`HealthPage`、`AutomationSettingsPanel` 及 `InboxPage` 全渠道台账与批量影响预览弹窗。

## [0.4.0] - 2026-12-04 (Hydrogen 动态推理等级路由)
- 实现 L0/L1/L2(`gemini-4-hydrogen-low`)/L3(`gemini-4-hydrogen-medium`) 动态路由，High/XHigh 双层硬拦截（422/400），禁止盲目升级，`agy_call_logs` 与 `/api/v1/organize/metrics`，完成 104 样本（208 次真实调用）A/B 验收报告（模型 P95 耗时 -27.0%、输出 Token -49.4%、Thinking Token -59.1%）。

## [0.3.0 / 0.3.1] - 2026-12-04
- 原生飞书官方 WebSocket 个人文件助手（零公网暴露、OpenClash Fake-IP 受控白名单、随手发文件归档、自然语言找文件与原件回传、带出处库内问答、L0 快捷指令）、标准库安全 `.docx`/`.xlsx`/`.pptx` 与代码配置提取器。

## [0.2.0 - 0.2.2] - 2026-12-04
- 本地 RapidOCR（80MP 自动缩放 + EXIF）、本地向量混合检索（RRF）、SHA-256 去重治理、SQLite WAL 在线热备、AGY 智能收件箱与自动归档。

## [0.1.0] - 2026-12-03

### Added
- **Phase 0**: Multi-agent governance (`AGENTS.md`), Python `3.12` pin via `uv`, `.gitignore`, `.env.example`, and full architecture/API/DB/security/search/UI contracts (`docs/`).
- **Phase 1 (Backend)**: Modular FastAPI backend (`backend/`) with SQLite WAL + FTS5 + Alembic migrations, admin auth (PBKDF2-SHA256 + `HttpOnly` cookie + `X-CSRF-Token` + login rate limiter), unified `path_guard` (allowlist, symlink escape defense, mandatory sensitive exclusions), pluggable `BaseExtractor` (PDF with page metadata & scanned-PDF detection, Markdown, TXT, Code, Images with EXIF & thumbnail cache), single-worker incremental indexer & job runner (add/modify/move/delete + cancel/retry/restart recovery + optional Watchdog), and `jieba` singleton Chinese/English FTS5 search with 1-char fallback and safe HTML-escaped `<mark>` snippets.
- **Phase 2 (Frontend)**: Linear-inspired React + TypeScript strict + Vite + Tailwind SPA (`frontend/`) with Dark/Light CSS Design Tokens, collapsible sidebar, `Ctrl+K` global command/search palette, `/` search focus, and 8 real-API pages (`Login`, `Home`, `Search`, `Assets`, `AssetDetail`, `Tags`, `Jobs`, `Settings`).
- **Phase 4 (Security Hardening)**: Added security response headers middleware (`X-Content-Type-Options: nosniff`, `X-Frame-Options: SAMEORIGIN`, `Referrer-Policy`, `/api/v1/*` CSP), production `Secure` cookie defaults & non-loopback warning, pagination cap (`page <= 1000`), RFC 6266 sanitized `Content-Disposition`, and verified immediate FTS5 row deletion on removed files.
- **Phase 5 (Deployment)**: Multi-stage non-root `backend/Dockerfile`, `frontend/Dockerfile` (`nginx-unprivileged`), `frontend/nginx.conf`, and Debian 12 resource-capped `compose.yaml` (`:ro` asset mount, persistent SQLite volume, isolated from Emanon).
- **Phase 6 (QA & Acceptance)**: Independent QA/security/performance suite (`tests/test_qa_acceptance.py`, 17 tests), `docs/QA_PLAN.md`, `docs/QA_REPORT.md`, `docs/PERFORMANCE_REPORT.md`, `docs/TESTING.md`, and `docs/BUG_TRACKER.md`.
- **RC1 Release Acceptance**:
  - Verified exact DB reflection match (10 core tables + `assets_fts` + `alembic_version`) and fixed Alembic `include_object` filtering (`alembic check` clean).
  - Hardened startup/registration guard to prevent writable thumbnail cache from overlapping any allowlisted source root (P0 safety fix) and added unbootstrapped fresh-DB startup warning.
  - Executed real Docker Compose deployment on non-root containers (`uid=1000` / `uid=101`), `:ro` mount enforcement, live concurrent search, SQLite online backup integrity check, and container restart persistence.
  - Eliminated duplicate edge security headers on `/api/*` in `frontend/nginx.conf` (`LV-109`), added `frontend/.dockerignore`, updated `README.md` / `.env.example`, and published `docs/RC1_ACCEPTANCE_REPORT.md` (76 automated tests, 0 failures).
