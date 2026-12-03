# LifeVault v0.4.1-rc.1 — 数据库迁移说明（Alembic `0006 → 0007`）

- **迁移文件**：[`backend/migrations/versions/0007_v04_automation.py`](../../backend/migrations/versions/0007_v04_automation.py)
- **迁移性质**：纯增量升级（保留全部 v0.3 / v0.4.0 表结构、`assets_fts` 与历史数据，不破坏旧资产、标签、索引、飞书配置与归档记录）。
- **新增 11 张表**：`automation_rules`, `automation_events`, `automation_runs`, `automation_action_runs`, `inbox_items`, `ai_admissions`, `notification_outbox`, `asset_operations`, `audit_events`, `health_incidents`, `scheduler_state`。
- **增量扩列（兼容旧数据）**：`index_jobs`（租约/心跳/重试字段）、`data_sources`（可信设备标识/空间阈值/健康状态）、`agy_call_logs`（`request_id`/`trigger_source`/`retry_count`/`fallback_reason`/`tokens_estimated`）。
- **已验证测试证据**：
  - 临时 SQLite WAL 库往返迁移 `0006 → 0007 → 0006 → 0007` 通过；
  - 两次 `alembic check` 均返回 `No new upgrade operations detected.`；
  - `PRAGMA integrity_check = ok`，外键违规 `0`，旧表与 FTS 数据 100% 完整保留。
- **备份约束**：禁止直接拷贝正在写入的 `.db` 主文件并忽略 `-wal`/`-shm`；必须使用在线热备（`BackupService` 或 `sqlite3 .backup`）。
