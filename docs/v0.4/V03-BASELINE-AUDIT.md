# LifeVault v0.4 Automation — 现状与 v0.3/v0.4.0 基线审计报告

> **审计时间**：2026-12-04  
> **仓库路径**：`/home/yang/Projects/LifeVault`  
> **当前分支与 Commit**：`main` @ `56ce9f0`（tag `v0.4.0`，工作区干净）  
> **当前真实版本号**：`0.4.0`（已包含 v0.3.x 飞书助手 + v0.3.1 Office/代码提取器 + v0.3.2 飞书 UX 修复 + v0.4.0 Hydrogen 动态推理等级路由）

---

## 1. 基线测试实测结果（全部真实运行）

| 套件 | 执行命令 | 实测结果 | 状态 |
|---|---|---|---|
| 后端单元测试与集成测试 | `cd backend && uv run pytest -q` | **177 passed, 3 warnings in 60.00s** | **PASS** |
| 后端与 Bridge 代码检查 | `cd backend && uv run ruff check . ../bridge` | **All checks passed!** | **PASS** |
| 前端单元测试 | `cd frontend && npm test -- --run` | **4 files / 10 passed in 2.01s** | **PASS** |
| 前端 Lint 检查 | `cd frontend && npm run lint` | **0 errors** | **PASS** |
| Hydrogen 104 样本 A/B 实测 | `tests/ab_hydrogen_benchmark.py`（前序验收） | **208/208 成功，0 越权，L0=0 调用** | **PASS** |

---

## 2. 现有能力核实（与 `/home/yang/0.4.md` 逐项对照）

| 领域 | 现有真实实现状态 | 与 `0.4.md` 的差异（v0.4 Automation 待补齐） |
|---|---|---|
| **数据库与迁移** | SQLite WAL + FTS5 + Alembic `0001`–`0006`（含 `assets`, `asset_contents`, `index_jobs`, `organize_logs`, `feishu_events`, `feishu_sessions`, `feishu_audit_logs`, `agy_call_logs`, `backup_records`, `settings`） | 缺少自动化规则/事件/运行表、统一 `inbox_items`、通知 `notification_outbox`、操作状态机 `asset_operations`、统一 `audit_events`、健康告警 `health_incidents`、`scheduler_state`，以及 `index_jobs` 心跳/Lease 字段 |
| **飞书连接与交互** | 官方 WS 长连接、白名单、`event_id`/`message_id` 双幂等、`feishu_sessions` 有限轮次 + TTL + `/new`、流式落盘 `_inbox/`、自然语言找文件与原件回传、带出处问答、Fake-IP 受控放行 | 缺少 **Transactional Outbox 主动通知**、告警冷却/静默时段、每日资产简报（L0）、以及 9 条新增 L0 快捷指令（`待处理`/`任务`/`失败`/`重复`/`磁盘`/`规则`/`简报`/`历史`/`帮助`） |
| **AI 路由与 Bridge** | `backend/app/ai/routing.py` + `agy_client.py` + `telemetry.py` + `bridge/lifevault_agy_bridge.py`：已实现 L0/L1/L2(`low`)/L3(`medium`) 路由、High/XHigh 双层拦截（422/400）、禁止盲目升级、`agy_call_logs` | 缺少 **用户 vs 后台每日调用预算分离**、**并发=1 信号量与熔断器（3 次失败冷却 5 分钟）**、以及 **外部 AI 数据授权分级（`deny`/`metadata_only`/`snippet`/`explicit_once`）与敏感文件外发拦截** |
| **Inbox 与文件归档** | Web 上传与飞书接收分别落盘 `_inbox/` 并触发 `ai_organize`；支持高置信度原子移动 + 重名递增 + 一键撤销 + `organize_logs` | 尚未收敛为统一 `InboxIngestService`（缺本地监听接收目录、统一状态机 `RECEIVING..UNDONE`、内容重复提示与孤立临时文件启动恢复）；尚未实现跨盘复制+SHA-256 校验与 `PLANNED..RECOVERY_REQUIRED` 崩溃恢复状态机 |
| **自动化规则引擎** | 尚无独立规则引擎（目前上传/飞书直连触发 `ai_organize`） | 需新建持久化 `Trigger → Condition(AND/OR) → Whitelist Action → Validation → Execution(幂等) → Audit` 引擎、8 条内置规则模板与 Dry-run，并切换旧触发入口避免双轨重复执行 |
| **健康监控** | 已有 `/api/v1/health`、`/api/v1/storage` 基础容量展示与外接硬盘空目录哨兵熔断 | 缺少挂载设备身份（`st_dev`）换盘校验、空间 WARNING/CRITICAL 阈值与迟滞防抖、任务心跳/Lease 超时回收、以及核心存活与可选依赖 `DEGRADED` 分离的聚合健康总览 |
| **前端界面** | 已有 Linear 风格 Web UI（Home/Search/Inbox/Assets/Tags/Duplicates/OCR/Storage/Jobs/Settings） | 需升级 `InboxPage`（全渠道状态/筛选/批量预览）、新增 `AutomationsPage` / `ActivityPage` / `HealthPage`（整合原 `/storage`）并扩展 `SettingsPage` |

---

## 3. Emanon 工程教训与技术债核查

1. **`AGENTS.md` 仍停留在 `v0.1.0`**：尚未永久写入 `/home/yang/0.4.md` 第 4 节的全部 Emanon 工程教训（禁止生产环境污染、禁止无限上下文、L0 优先、零公网暴露、Fake-IP/SSRF 防护、密钥安全、agy 权限约束、8GB 资源约束、数据所有权）。→ **必须在 Phase 1 立即更新 `AGENTS.md`**。
2. **`compose.yaml` 与 `.env.example` 滞后**：`compose.yaml` 顶部注释仍标 `v0.1.0`，未包含上传收件箱 `:rw` 挂载及 Bridge/飞书可选配置示例。→ **Phase 1/8 同步清理**。
3. **测试启动期环境隔离守卫**：现有测试均使用 `tmp_path` + Fake 客户端，但缺少 `conftest.py` 级强制启动断言（防止误读宿主机 `.env` 或指向真实 `/vault` / `/srv/lifevault`）。→ **Phase 1 补齐硬拦截**。
4. **飞书长连接/外链安全**：大文件回传的局域网链接指向需认证的 Web 界面，不暴露宿主机绝对路径；Phase 1 回归时再复核。
5. **GPT-6.2 Sol 后端独立审计补充（已完成，`main @ 56ce9f0`，`integrity_check=ok`，外键违规 0，`177 passed in 57.31s`）**：
   - **数据库现状**：实测 22 张 ORM 表 + `alembic_version` + `assets_fts`（24 个逻辑对象 + 5 张 FTS shadow 表），外键完整性 0 违规。
   - **Critical/High 优先封堵项**：
     - `organize.py` 先执行 `link/unlink` 再提交 DB 与 `organize_logs`，`uploads.py` 先发布文件再提交 SQLite，进程中断会导致实物与索引不一致；且现有 `organize_logs` 随资产 `ON DELETE CASCADE` 级联删除，无法作为独立不可删审计记录。→ 必须升级为 `asset_operations`（先持久化意图再操作 + 崩溃恢复）与独立 `audit_events`（不级联删除）。
     - 现有挂载保护未绑定持久设备身份：若另一块非空硬盘挂在同一路径，扫描器仍可能将旧库缺失项误删。→ 必须绑定可信设备标识后再允许扫描清理、收件与归档。
     - 飞书 `Transport` 当前仅支持回复入站消息，需补充主动发送入口与 `notification_outbox`；`BackupService.restore` 需扩展至暂停规则/归档/Outbox 领取，防止恢复后盲目重投 `DELIVERY_UNKNOWN` 消息。
     - Bridge 图片分类读取临时预览路径的权限边界需在 Phase 1/4 明确审计并符合 P0-4 约束。
6. **DeepSeek V4.1 Flash 独立安全与隔离基线审计（已完成，结论：测试隔离与密钥卫生 PASS，2 项小缺口纳入 Phase 1）**：
   - **PASS**：`backend/tests/conftest.py` 全量使用 `tmp_path` 隔离；仓库无 `dotenv` 依赖，`.gitignore` 排除 `.env`/`.env.*`/SQLite/缓存，测试不会读取生产 `.env` 或污染 `/vault`；`tests/test_rc1_live_docker.py` 在无 Docker 环境下安全 `skip`。
   - **P2（Phase 1 修复）**：`tests/test_qa_acceptance.py:31` 硬编码 `/home/yang/LifeVault-Test`，缺失时静默跳过而非显式 `pytest.skip` 或合成 `tmp_path` 语料。
   - **P3（Phase 1 修复）**：补齐 `conftest.py` 级 `autouse` 隔离守卫断言（严禁测试指向生产路径或带入生产飞书/Bridge 凭据），并更新 `AGENTS.md` 固化全部 Emanon 工程纪律与三 Agent 职责边界。
