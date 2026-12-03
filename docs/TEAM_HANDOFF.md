# LifeVault v0.3.0 — 团队交接记录（Handoff）

## Phase 0 交接契约（Gemini → GPT → DeepSeek → User）

1. **Gemini → GPT（已交接）**
   - 小主机实测：`open.feishu.cn -> 198.18.5.134`（OpenClash Fake-IP `198.18.0.0/15`），HTTPS 200 可达。
   - 架构决策：飞书长连接作为 `lifevault-backend` 内置后台守护线程运行（共享 SQLite WAL 与 `JobRunner`，零额外容器内存）。
   - 安全红线：严禁将 `FEISHU_APP_SECRET` 写入任何代码、文档、日志或 API 响应。
2. **GPT → Gemini & DeepSeek（进行中）**
   - 待 GPT 完成 `docs/DATABASE.md`（Alembic `0005`）与 `docs/API.md`（`/api/v1/feishu/*`、`POST /feishu/intent`、`POST /feishu/qa`）。
3. **DeepSeek 评审（下一顺位）**
   - 收到 GPT 设计后，独立评审白名单越权、事件幂等、Fake-IP SSRF 边界、大文件流控、提示词注入、只读源保护与测试隔离，输出 `docs/QA_V0.3_REPORT.md`（Phase 0 QA 清单）。
4. **Phase 0 停步审批**
   - 三方 Phase 0 文档齐备后立即停步，向用户汇报并等待批准，再进入 Phase 1（GPT 后端）→ Phase 2（GPT Bridge 扩展）→ Phase 3（Gemini 亲自实现前端）→ Phase 4（DeepSeek 独立 QA + 真实小主机验收）。
