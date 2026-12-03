# LifeVault v0.4 Automation — 三 Agent 研发分工与协作纪律

> **硬性规则**：本项目仅由以下三名正式研发 Agent 协同交付（`agy` 仅作为底层推理能力，非第四个 Agent）。严禁越权修改他人负责目录，严禁伪造测试或审查记录。

---

## 1. 角色与文件所有权

| Agent | 角色 | 严格文件所有权 | 核心交付职责 |
|---|---|---|---|
| **Gemini 4 Neon**（Lead） | 首席架构师 / 前端主工程师 / 集成与发布负责人 | `frontend/**`、`AGENTS.md`、`CHANGELOG.md`、`README.md`、`compose.yaml`、`docs/v0.4/ARCHITECTURE.md`、`API-CONTRACTS.md`、`ROADMAP.md`、`RISK-REGISTER.md`、`AGENT-ASSIGNMENTS.md`、`RESOURCE-BUDGET.md`、`V03-BASELINE-AUDIT.md`、`RELEASE-NOTES.md` | 1. 现状审计与架构/契约拍板<br>2. **亲自完成全部 `frontend/**` 开发**（Inbox 升级、Automations、Activity、Health、Settings 扩展，禁止转包 GPT）<br>3. 审查 GPT 后端代码与接口一致性<br>4. 协调处理 DeepSeek QA 缺陷并做最终发布判断 |
| **GPT-6.2 Sol** | 后端与基础设施工程师 | `backend/**`、`bridge/**`、`docs/v0.4/AUTOMATION-ENGINE.md`、`INBOX.md`、`AI-ROUTER.md`、`FEISHU-NOTIFICATIONS.md`、`AUDIT-AND-UNDO.md`、`HEALTH-MONITOR.md`、`DATABASE-MIGRATION.md`、`DEPLOYMENT.md`、`ROLLBACK.md` | 1. 单一协调迁移 `0007_v04_automation.py`（禁止并发冲突迁移）<br>2. P0-2 Automation Engine、P0-3 Unified Inbox、P0-4 AI Budget/Circuit-Breaker/Auth、P0-5 Notification Outbox + 每日简报 + 9 条新 L0 指令、P0-6 Asset Operations/Undo/Audit、P0-7 Health Monitor<br>3. 后端全量隔离单测与故障注入测试 |
| **DeepSeek V4.1 Flash** | 独立 QA / 安全审计 / 性能验证工程师 | `tests/**`、`docs/v0.4/SECURITY-REVIEW.md`、`PERFORMANCE-REPORT.md`、`QA-ACCEPTANCE-REPORT.md`、`KNOWN-ISSUES.md` | 1. 独立代码审查与安全审计（SSRF/Fake-IP/路径穿越/越权/密钥/隔离）<br>2. 独立复跑测试矩阵、迁移恢复验证、故障注入与资源实测<br>3. 保持 QA 独立性：**不得修改产品代码或删除失败用例**，发现缺陷提交对应开发修复后独立复测 |

---

## 2. 协作与汇报规范
- **分支策略**：Phase 1 获批后在独立分支（如 `develop/v0.4-automation`）按阶段提交清晰 commit，每阶段经测试通过后再推进下一阶段。
- **接口变更协议**：后端如需微调 `docs/v0.4/API-CONTRACTS.md` 中的字段或状态码，必须先书面通知 Gemini 同步前端类型定义。
- **每次交付汇报必须包含**：实际完成任务、修改文件清单、Git commit、实测命令与结果、已知风险、未完成项。
