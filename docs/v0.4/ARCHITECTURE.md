# LifeVault v0.4 Automation — 系统架构设计

> **状态**：Phase 0 架构设计（待项目所有者批准后进入 Phase 1）  
> **基线版本**：`v0.4.0`（commit `56ce9f0`，已含 v0.3.x 飞书助手 + Hydrogen L0–L3 动态路由）  
> **核心原则**：Local-first、Privacy-first、L0-first、Safety-first、单 SQLite WAL、无新增重型中间件

---

## 1. 架构总览

v0.4 Automation 在现有 FastAPI + SQLite WAL + 单 Worker `JobRunner` + 飞书官方 WS `Worker` + 宿主机 `lifevault-agy-bridge` 架构之上，以**进程内模块化扩展**方式新增五大核心子系统，不引入 Redis / Celery / RabbitMQ / PostgreSQL / 独立守护进程：

```mermaid
flowchart TD
    subgraph Channels["统一输入渠道 (P0-3 Unified Inbox)"]
        C1["飞书 WS (文件 / 图片 / 备忘)"]
        C2["Web 上传 (/api/v1/assets/upload)"]
        C3["授权本地接收目录 (WatchManager)"]
    end

    C1 & C2 & C3 --> INBOX["Unified Inbox Service\n流式落盘 -> 临时文件 -> SHA-256 -> 安全提交 -> inbox_items"]
    INBOX --> EVT["持久化事件总线\nautomation_events (SQLite)"]

    subgraph Engine["自动化与调度核心 (P0-2 & P0-7)"]
        SCH["Lightweight Scheduler\n(进程内定时循环: 60s/5m/每日简报)"]
        AE["Automation Engine\nTrigger -> Condition(AND/OR) -> Whitelist Action\n-> Validation -> Execution(幂等键) -> Audit"]
        HM["Health Monitor (L0)\n存储挂载/容量迟滞 + 任务心跳/Lease + 服务状态分离"]
    end

    SCH --> EVT
    HM --> EVT
    EVT --> AE

    subgraph Execution["受控执行层 (P0-4, P0-5, P0-6)"]
        AI["AI Gateway / Router (P0-4)\nL0 -> L1 -> L2(low) -> L3(medium)\n并发=1 + 预算 + 熔断 + 数据授权分级"]
        OP["Asset Operation & Undo Engine (P0-6)\nPLANNED -> VALIDATED -> EXECUTING -> COMMITTED\n同盘原子移动 / 跨盘复制+SHA-256校验 / 崩溃恢复"]
        OUT["Notification Outbox (P0-5)\nSQLite Transactional Outbox\n去重 + 冷却 + 静默时段 + 每日简报(L0)"]
    end

    AE --> AI & OP & OUT
    OP --> AUD["audit_events (应用层仅追加审计日志)"]
    OUT --> FS["飞书官方 WS / Open API\n(零公网暴露 + Fake-IP 受控白名单)"]
```

---

## 2. 六大 P0 模块设计

### 2.1 P0-2：Automation Engine（自动化规则引擎）
- **流水线**：`Trigger → Condition → Action → Validation → Execution → Audit`。
- **持久化状态**：规则、事件、执行批次与动作执行记录全部落 SQLite，服务重启后可恢复未完成事件且凭幂等键（`event_id + rule_id + rule_version + action_index`）保证**绝不重复移动文件或重复发通知**。
- **规则快照与版本**：修改规则时递增 `version` 并写入快照 JSON，历史执行记录永久绑定当时的 `rule_version` 与规则快照。
- **安全边界**：
  - 条件评估器仅支持声明式字段 + 安全比较符 + `AND/OR` 组合（禁止 `eval`/`exec`/JS/Shell）；正则限制模式长度（≤ 128 字符）、最大条件数（≤ 16）、单次匹配输入长度（≤ 1024 字符）。
  - 动作仅允许 12 项白名单动作（索引/OCR/向量化/整理/打标签/归档建议/托管区归档/入待确认队列/重复报告/飞书通知/审计事件/资产简报）。
  - 循环与防爆护栏：单事件最大动作数（默认 `8`）、最大事件传播深度（默认 `2`）、循环触发检测、冷却时间（`cooldown_seconds`）、最大执行次数（`max_executions`）、有限重试 + 指数退避。
- **v0.3 入口切换**：现有 `assets/upload` 与飞书收件后的直接入队逻辑统一改为发布 `asset.received` 事件，由内置规则模板驱动后续动作，避免新旧两套机制重复执行。
- **8 条内置规则模板**：初始上线处于 `disabled` 或 `dry_run` 状态，经用户确认后分批启用。

### 2.2 P0-3：Unified Inbox（统一资产接收中心）
- **统一入口**：`InboxIngestService` 接管飞书文件/图片/备忘、Web 上传、以及已授权本地接收目录。
- **10 步安全落盘流程**：身份校验 → 幂等检查（`source_channel + external_event_id`）→ 磁盘空间与挂载检查 → 流式接收（严禁整文件读入内存，实时校验字节上限）→ 同文件系统临时文件 → MIME/扩展名校验（不执行、不自动解压）→ 流式 SHA-256 → 防覆盖安全提交（`O_EXCL` / 重名递增）→ 创建 `inbox_items` + `assets` 记录 → 发布 `asset.received` 事件。
- **状态机**：`RECEIVING → RECEIVED → PROCESSING → PENDING_REVIEW / ARCHIVING → ARCHIVED / FAILED / CANCELLED / UNDONE`。OCR/向量/AI 细分状态继续由 `asset_contents` 与 `index_jobs` 维护。
- **双去重**：事件去重（拦截重推，不重复入库）vs 内容去重（SHA-256 相同默认保留来源记录并标记 `duplicate_of_asset_id`，绝不擅自删除）。
- **启动孤立文件恢复**：扫描 `_inbox/.tmp-*` 清理超期不完整临时文件；发现已提交但缺少 `assets` 记录的文件转为 `FAILED / RECOVERY_REQUIRED` 等待人工处理，绝不盲删。

### 2.3 P0-4：L0–L3 AI Gateway / Router（在 v0.4.0 Hydrogen 基础上补齐预算/熔断/授权）
- **已实现（v0.4.0）**：L0 零 AI、L1 本地 OCR/向量、L2 默认 `gemini-4-hydrogen-low`、L3 按需 `gemini-4-hydrogen-medium`、High/XHigh 双层拦截（422/400）、禁止盲目升级、`agy_call_logs`。
- **本次补齐**：
  1. **调用预算分离**：区分「用户主动请求预算」与「后台自动任务预算」（默认：agy 并发 `1`、后台每日 L2 上限 `50`、每日 L3 上限 `10`、L2 超时 `60s`、L3 超时 `120s`、单次最多重试 `1` 次）。预算耗尽时后台任务转 `PENDING_REVIEW` 或延迟，不阻塞用户飞书查询。
  2. **熔断器**：连续失败 `3` 次触发 `5` 分钟冷却（可配置），熔断期间 L0/L1/关键词搜索与 Inbox 接收继续正常工作。
  3. **数据授权分级**：配置项 `ai_data_policy` 支持 `deny`（禁止外发）/ `metadata_only`（仅元数据）/ `snippet`（必要正文片段）/ `explicit_once`（单次明确授权），并对敏感文件名/扩展名/路径强制禁止自动外发。

### 2.4 P0-5：飞书主动通知 Outbox 与每日简报
- **Transactional Outbox**：业务状态更新与写入 `notification_outbox` 在同一 SQLite 事务内提交；状态机 `PENDING → SENDING → SENT / FAILED / SUPPRESSED / DELIVERY_UNKNOWN`。
- **去重与降噪**：按 `dedup_key` 合并相同告警、单类告警冷却（默认 `60` 分钟）、静默时段（默认 `23:00–08:00`，时区 `Asia/Singapore`，可配置允许 CRITICAL 穿透）、最大发送频率限流、异常恢复通知。
- **每日资产简报（L0 零 AI）**：默认 `20:30` 按本地日期 + 目标用户去重（`daily_brief:YYYY-MM-DD:<chat_id>`），全量数据来自真实 SQLite 聚合与 Health 快照；重启不重复发送，错过时间按当日单次补发窗口处理。
- **新增 L0 快捷指令**：在 v0.3 基础上新增 `待处理`、`任务`、`失败`、`重复`、`磁盘`、`规则`、`简报`、`历史`、`帮助`，全部 0 次 `agy` 调用；多项待确认/可撤销时返回编号或操作 ID，防止误操作。

### 2.5 P0-6：可撤销资产操作与持久化审计日志
- **资产操作状态机（`asset_operations`）**：`PLANNED → VALIDATED → EXECUTING → COMMITTED / FAILED / RECOVERY_REQUIRED → UNDO_PENDING → UNDONE / UNDO_FAILED`。
- **同文件系统 vs 跨文件系统归档**：
  - 同盘：校验源文件/权限/挂载/目标不冲突 → 写入 `PLANNED/EXECUTING` → 无覆盖原子移动 → 校验结果 → 更新 `assets` + `assets_fts` → `COMMITTED`。
  - 跨盘：检查容量 → 复制到目标盘临时文件 → 校验大小与 SHA-256 → `fsync` 文件与目录 → 安全无覆盖提交 → 更新 DB → 确认有效后再按托管区策略清理源文件（只读外部源绝不删除源文件）。
- **启动崩溃恢复**：检测残留 `EXECUTING` 记录，交叉比对源/目标存在性与 SHA-256；可确定安全的自动收敛，无法确定的转 `RECOVERY_REQUIRED` 等待人工处理，绝不猜测删文件。
- **严格撤销校验**：撤销前校验支持撤销、未撤销、当前文件存在、SHA-256 未变更、原路径安全且未被占用、数据源已挂载；冲突时拒绝覆盖并提示人工处理。撤销本身追加新审计事件。
- **应用层仅追加审计日志（`audit_events`）**：与普通运行日志分离，支持按资产、操作类型、规则、时间、执行来源（Web/飞书/规则/后台任务/恢复）筛选与脱敏导出。

### 2.6 P0-7：磁盘与任务健康监控（L0 零 AI）
- **存储健康**：检查挂载设备号（`st_dev`）与哨兵文件（区分真实外接硬盘与底层空目录）、剩余空间与 inode、缓存/DB/向量/日志占用；支持 **WARNING（<20% 或 <10GB）/ CRITICAL（<10% 或 <5GB）+ 告警迟滞**（例如恢复需高出阈值 2% 或 1GB），防止抖动刷屏。
- **设备掉线与身份校验**：掉线时暂停扫描/写入/归档并 **100% 保留索引与资产**；恢复时核验设备哨兵/身份（防止不同硬盘挂在同路径被误认），一致后再增量扫描并发送恢复通知。
- **任务健康**：为 `index_jobs` 增加 `worker_id`、`lease_until`、`heartbeat_at`、`retry_count`，按心跳判定卡死而非仅凭时长；有文件副作用的任务超时后先走恢复检查，不盲目重跑。
- **服务健康状态分离**：`HEALTHY / DEGRADED / UNAVAILABLE / UNKNOWN`；飞书断连或 agy 不可用标记为 `DEGRADED`，**绝不导致 `/api/v1/health` 失败或触发 Docker 重启**。
- **明确边界**：LifeVault 自身完全宕机时内部监控无法发送飞书告警，将在文档与 UI 中诚实标注。

---

## 3. 数据库迁移计划（Alembic `0007_v04_automation.py`）

坚持**单 SQLite WAL 架构**，优先复用现有表（`assets`、`index_jobs`、`organize_logs`、`feishu_events`、`feishu_sessions`、`feishu_audit_logs`、`agy_call_logs`、`backup_records`、`settings`），通过单一协调迁移 `0007_v04_automation.py` 增量扩展：

| 表名 | 动作 | 核心用途 |
|---|---|---|
| `index_jobs` | 增量加列 | `worker_id`, `lease_until`, `heartbeat_at`, `retry_count`, `max_retries` |
| `data_sources` | 增量加列 | `expected_device_id`, `warn_free_pct`, `crit_free_pct`, `last_health_state` |
| `agy_call_logs` | 增量加列 | `request_id`, `trigger_source` (`user`/`background`), `retry_count`, `fallback_reason`, `tokens_estimated` |
| `automation_rules` | 新建 | 规则定义、版本、快照、优先级、冷却、最大执行次数、干跑模式 |
| `automation_events` | 新建 | 持久化触发事件（唯一 `event_key`、传播深度 `depth`、状态） |
| `automation_runs` | 新建 | 规则执行批次 `UNIQUE(event_id, rule_id, rule_version)` + 规则快照 + `dry_run` |
| `automation_action_runs` | 新建 | 动作级执行明细 `UNIQUE(run_id, ordinal)` + 确定性幂等键 + 重试/退避 |
| `inbox_items` | 新建 | 统一收件台账（`UNIQUE(channel, origin_key)`、暂存/发布状态、相对路径、SHA-256、大小、可空资产引用、重复哈希索引） |
| `ai_admissions` | 新建 | 原子预留按日、档位（L2/L3）及用户/后台预算额度，结果沿用 `agy_call_logs` |
| `notification_outbox` | 新建 | Transactional Outbox（稳定送达键、provider UUID、到期/重试/冷却、`DELIVERY_UNKNOWN`、每日简报按时区日期+接收人唯一） |
| `asset_operations` | 新建 | 资产操作状态机、前后路径/设备身份/SHA-256、唯一 `undo_of` 与恢复标记 |
| `audit_events` | 新建 | 应用层仅追加统一审计流（保留原始实体标识，**不随资产级联删除**） |
| `health_incidents` | 新建 | 当前活跃告警、迟滞状态、首次触发与恢复时间 |
| `scheduler_state` | 新建 | 轻量定时任务游标（每日简报去重日期、监控上次检查时间） |

> 约束：所有写事务严格短事务化，严禁在 SQLite 事务内等待 `agy` 或飞书网络 I/O；核心幂等键全部建 `UNIQUE` 索引。

---

## 4. 前端导航与界面架构（Linear 风格）

在现有侧边栏上保持紧凑克制，不堆叠冗余入口：
- 保留现有：概览 (`/`)、智能搜索 (`/search`)、资产库 (`/assets`)、标签分类 (`/tags`)、重复文件 (`/duplicates`)、OCR (`/ocr`)、任务中心 (`/jobs`)、设置 (`/settings`)。
- 升级与新增 4 个核心页面（与 `/home/yang/0.4.md` §7 对齐）：
  1. **收件箱 (`/inbox`)**：升级现有 `InboxPage`，展示全渠道状态（未处理/处理中/待确认/失败/已归档）、来源筛选、批量操作前影响预览、重试与历史。
  2. **自动化 (`/automations`)**：规则列表、开关、内置模板受控配置、Dry-run 预览、手动触发与执行历史。
  3. **动态与审计 (`/activity`)**：统一时间线（接收/归档/标签/自动化/撤销/通知/存储异常/恢复），支持筛选、详情与合法撤销。
  4. **系统健康 (`/health`)**：合并并升级原 `/storage`（保留 `/storage` 路由重定向至 `/health` 避免断链），展示存储挂载与空间、DB、飞书 WS、agy Bridge、任务队列、AI 预算用量、最近备份与当前告警。
  5. **设置页 (`/settings`)**：扩展自动化、AI 预算与数据授权、通知与静默时段、每日简报、磁盘阈值与审计保留策略面板。
