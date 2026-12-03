# LifeVault v0.4 Automation — API 接口契约

> **状态**：Phase 0 契约草案（Gemini 与 GPT 并行开发依据；所有接口挂载于 `/api/v1`，需管理员 Session Cookie，所有变更接口强制 `X-CSRF-Token`）

---

## 1. Automation Engine（`/api/v1/automations`）

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/api/v1/automations/rules` | 列出所有自动化规则（含启用状态、优先级、版本、最近执行时间、累计次数、最近失败原因） |
| `GET` | `/api/v1/automations/rules/{rule_id}` | 获取规则详情、条件/动作配置与历史版本快照 |
| `PATCH` | `/api/v1/automations/rules/{rule_id}` | 更新规则开关、优先级、冷却时间、受控参数或 `dry_run`（自动递增 `version` 并留存快照；校验禁止非法动作与超限正则） |
| `POST` | `/api/v1/automations/rules/{rule_id}/dry-run` | 对指定事件或最新样本执行无副作用 Dry-run，返回命中条件与预计动作列表 |
| `POST` | `/api/v1/automations/rules/{rule_id}/trigger` | 手动触发一次规则（支持指定 `asset_id` 或空上下文），返回 `run_id` |
| `GET` | `/api/v1/automations/runs` | 分页查询执行历史（支持 `rule_id`, `status`, `dry_run`, `limit`, `offset`） |

---

## 2. Unified Inbox（`/api/v1/inbox`）

> 兼容保留现有 `/api/v1/organize/inbox` 与 `/api/v1/assets/upload`，统一底层写入 `inbox_items`。

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/api/v1/inbox/items` | 分页查询统一收件箱（支持 `status`, `channel` (`feishu_file`/`feishu_image`/`feishu_note`/`web_upload`/`local_watch`), `since`, `limit`, `offset`），返回各状态计数 |
| `GET` | `/api/v1/inbox/items/{item_id}` | 查看单条接收记录、OCR/索引/整理子状态、重复提示与操作历史 |
| `POST` | `/api/v1/inbox/items/{item_id}/confirm` | 确认归档建议（可选指定托管区目标子目录 `target_folder`） |
| `POST` | `/api/v1/inbox/items/{item_id}/reject` | 驳回归档建议（保留原位并标记） |
| `POST` | `/api/v1/inbox/items/{item_id}/retry` | 重试失败项（创建新幂等尝试） |
| `POST` | `/api/v1/inbox/batch/preview` | 批量操作预览：输入 `item_ids` 与 `action`，返回每个文件的源路径、目标路径与潜在冲突 |
| `POST` | `/api/v1/inbox/batch/apply` | 执行已预览的批量确认/驳回操作，返回逐项结果 |

---

## 3. Activity, Asset Operations & Undo（`/api/v1/activity` & `/api/v1/operations`）

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/api/v1/activity` | 分页查询统一审计事件流（支持 `asset_id`, `event_type`, `actor_type`, `rule_id`, `since`, `until`, `limit`, `offset`） |
| `GET` | `/api/v1/activity/export` | 导出脱敏 JSON/CSV 审计报告（绝不含密钥或非授权路径） |
| `GET` | `/api/v1/operations` | 查询资产操作记录（含 `PLANNED/COMMITTED/RECOVERY_REQUIRED/UNDONE` 状态） |
| `POST` | `/api/v1/operations/{operation_id}/undo` | 执行带完整前置校验（哈希/占用/挂载/权限）的安全撤销；冲突时返回 `409 OPERATION_UNDO_CONFLICT` |

---

## 4. Health Monitor（`/api/v1/health/overview`）

> 注意：`GET /api/v1/health`（公开探活接口）**始终仅反映后端核心与 SQLite 存活**，飞书断开或 agy 不可用不会令其返回 5xx，避免触发 Docker 无限重启。

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/api/v1/health/overview` | 返回聚合系统健康视图：`overall_status` (`HEALTHY`/`DEGRADED`/`UNAVAILABLE`), `services` (backend/sqlite/ocr/vector/agy_bridge/feishu_ws/outbox/automation), `storage` (数据源挂载/设备身份/剩余空间/inode/缓存与DB大小), `tasks` (队列/运行/失败/最旧等待/心跳异常), `ai_budget` (今日 L2/L3 用户与后台用量 + 熔断状态), `last_backup`, `active_incidents`, `recent_recoveries` |
| `POST` | `/api/v1/health/check` | 手动触发一次轻量健康检查（L0，防高频节流） |
| `GET` | `/api/v1/health/incidents` | 分页查询历史与当前健康告警事件 |

---

## 5. Notifications & Daily Brief（`/api/v1/notifications`）

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/api/v1/notifications/outbox` | 分页查询通知队列与发送状态（`PENDING/SENDING/SENT/FAILED/SUPPRESSED/DELIVERY_UNKNOWN`） |
| `POST` | `/api/v1/notifications/brief/preview` | 实时生成一份 L0 每日资产简报预览（不发送飞书消息） |
| `POST` | `/api/v1/notifications/brief/send` | 手动触发发送今日简报到白名单飞书会话（走 Outbox） |

---

## 6. Settings 扩展（`GET/PATCH /api/v1/settings`）

新增受控非敏感配置项（敏感凭据仍仅通过生产环境变量注入，API 仅返回已配置状态）：
- **AI 预算与授权**：`ai_daily_bg_l2_limit` (`50`), `ai_daily_l3_limit` (`10`), `ai_l2_timeout_s` (`60`), `ai_l3_timeout_s` (`120`), `ai_circuit_failures` (`3`), `ai_circuit_cooldown_s` (`300`), `ai_data_policy` (`deny` | `metadata_only` | `snippet` | `explicit_once`)
- **通知与简报**：`notify_enabled` (`true`), `notify_quiet_start` (`"23:00"`), `notify_quiet_end` (`"08:00"`), `notify_quiet_allow_critical` (`true`), `notify_cooldown_minutes` (`60`), `notify_timezone` (`"Asia/Singapore"`), `daily_brief_enabled` (`true`), `daily_brief_time` (`"20:30"`)
- **磁盘阈值与保留**：`disk_warn_free_pct` (`20`), `disk_warn_free_gb` (`10`), `disk_crit_free_pct` (`10`), `disk_crit_free_gb` (`5`), `audit_retention_days` (`180`), `inbox_max_file_mb` (`50`)

---

## 7. 统一错误码约定
- `403 READ_ONLY_SOURCE`：试图修改/移动/删除外部只读数据源
- `409 OPERATION_UNDO_CONFLICT`：文件已修改或原路径被占用，禁止盲目覆盖撤销
- `409 STORAGE_UNAVAILABLE`：数据源未挂载或设备身份不匹配
- `422 AUTOMATION_RULE_INVALID`：非法动作、超限条件/正则或越权路径
- `422 AGY_MODEL_NOT_ALLOWED`：请求被禁用的 High/XHigh 模型
- `429 AI_BUDGET_EXCEEDED` / `503 AI_CIRCUIT_OPEN`：预算耗尽或熔断生效（触发安全降级）
