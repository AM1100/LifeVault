# LifeVault

> **你的数字人生，完全掌握在自己手中。**

**LifeVault** 是一款 **本地优先（Local-first）、隐私优先（Privacy-first）、轻量高效** 的个人数字资产管理系统，专为低功耗 Debian 12 小主机（如 Intel Core i3-8140U / 8GB RAM / 128GB SSD）以及个人 Linux 工作站/NAS 环境设计。

系统 **100% 本地离线运行**，不上传任何个人文件、不依赖外部云端 API，在保护原始归档目录只读安全的前提下，提供中英文全文检索、语义混合检索、本地 OCR、重复文件治理与在线热备份等完整能力。

---

## 核心特性（v0.4.0）

### 0. Hydrogen 动态推理等级路由（v0.4.0 新增）
- **四层模型按需路由（L0 / L1 / L2 / L3）**：
  - **L0（0 次 AI 调用）**：`状态`、`最近`、`撤销`、`确认`、`/new`、`1`~`9`、`刚才那张` 等快捷指令全部纯程序逻辑秒级响应。
  - **L1（0 次 AI 调用）**：本地 CPU RapidOCR、384 维向量化与 SQLite FTS5 + 向量混合检索。
  - **L2（默认 `gemini-4-hydrogen-low`）**：自然语言意图识别、搜索关键词提取、文件分类、标签/命名建议、简短摘要、归档建议、结构化 JSON 与单资产普通问答。
  - **L3（按需 `gemini-4-hydrogen-medium`）**：用户主动提出的复杂问题、多文档问答与跨文档综合分析。
- **安全与成本硬护栏**：`High` / `XHigh` 默认禁用（配置接口返回 `422`，Bridge 强制拒绝返回 `400`）；禁止 L2 失败或低置信度任务无条件升级到 L3（低置信度归档自动进入「智能收件箱」等待人工复核）；不改动宿主机全局 `agy` 默认配置与 OAuth 登录态。
- **可观测性与 104 样本实测验收**：新增 `agy_call_logs` 调用指标表与 `GET /api/v1/organize/metrics`，Web 设置页实时展示各层级/模型调用次数、失败率、平均耗时与真实 Token 消耗。在 104 个独立非敏感样本（208 次真实调用）的 A/B 实测中，`Low` 与 `Medium` 准确率与 JSON Schema 合法率（100%）完全持平，同时将**模型 P95 推理耗时降低 27.0%、平均输出 Token 降低 49.4%、Thinking Token 降低 59.1%**，详见 [Hydrogen A/B 实测报告](docs/V0.4_HYDROGEN_AB_REPORT.md)。

### 1. 原生飞书个人文件助手（v0.3.0 / v0.3.1）
- **官方 WebSocket 长连接**：零公网暴露、兼容 OpenClash Fake-IP（仅对核验飞书精确主机放行 `198.18.0.0/15`），单用户白名单静默拦截未授权会话，双 ID（`event_id` / `message_id`）持久化幂等去重。
- **随手发文件自动归档**：在飞书发送文件/图片/备忘文本，流式安全落盘托管区 `_inbox/`，走现有 `ai_organize`（含 OCR / 沙盒直接看图）流水线并异步回推归档结果；支持回复 `撤销` 或 `确认`。
- **自然语言找文件 & 带出处库内问答**：通过宿主机 `lifevault-agy-bridge`（严格零工具隔离 + JSON Schema 校验）解析意图，高置信唯一命中直接回传原文件（超限自动返回简介 + 局域网下载链接），多候选回复序号 `1`~`9` 即刻回传；库内问答严格基于检索片段并标注出处。
- **L0 零模型快捷指令**：`状态`、`最近`、`撤销`、`确认`、`/new`、数字选文件全部走纯程序逻辑（0 次 AI 调用），Bridge 不可用时自动降级回退本地 FTS5 检索。
- **设置页「飞书助手」面板**：实时展示长连接状态、脱敏凭据状态、非敏感开关/回传体积限制与最近交互审计日志。

### 1. Antigravity CLI (`agy`) 深度联动：智能收件箱、自动归档、标签与简介
- **宿主机受控 Bridge 架构**：Docker 容器通过内部网桥网关（`172.18.0.1:8765`）与共享密钥鉴权调用宿主机 `lifevault-agy-bridge` 服务，容器无需 `--privileged`、不挂宿主机根目录，内置 5 重提示词注入防御（空隔离目录、严格工具拒绝、`stdin=DEVNULL`、正文截断定界、JSON Schema + Pydantic 双重校验）。
- **双轨智能归档**：上传文件默认落盘 `_inbox/`，后台单 Worker 异步调用 `agy` 分析正文/OCR 摘要并结合已有目录树与高频标签；高置信度（默认 `≥ 0.80` 且命中白名单目录）自动原子归档并写入中文一句话简介与 AI 标签；低置信度/空内容/新建顶层目录进入 **「智能收件箱」** 等待一键采纳、微调或忽略。
- **重名防覆盖与一键撤销**：目标重名自动递增为 `name (2).ext`，每次移动写入 `organize_logs` 审计日志，单事务同步更新 `assets` 与 `assets_fts`（100% 保留原有 `asset.id`、SHA-256、OCR、向量与访问记录），随时支持 **一键撤销（Undo）** 恢复原路径。
- **Linear 极简目录树浏览**：左侧边栏新增带角标的「智能收件箱」与可折叠「目录树」，列表与详情页直接展示一句话简介、AI/手动标签区分及整理审计时间线。

### 1. 安全的读写分离存储与外接硬盘保护
- **授权白名单数据源**：仅索引明确授权的本地目录，支持自定义排除规则，支持按目录配置 `.lifevault-source` 哨兵文件。
- **只读归档保护（`:ro`）**：主归档目录以只读方式挂载进容器，所有分类、标签与索引操作绝不修改或删除原始文件；对只读源调用删除接口会强制返回 `403 READ_ONLY_SOURCE`。
- **独立上传收件箱（`:rw`）**：支持通过 Web 界面或 `POST /api/v1/assets/upload` 安全上传文件到独立可写收件箱并自动入库索引，并支持对上传收件箱内的资产执行单条或批量安全删除。
- **外接硬盘空目录熔断**：扫描前校验挂载状态与哨兵文件，若已索引数据源突然变为空目录（如外接硬盘掉线/卸载），立即触发熔断并 **100% 保留原有资产与索引记录**。

### 2. 中英文全文 + 向量混合检索
- **SQLite WAL + FTS5 + `jieba` 分词**：支持中文 2 字/多字词切分（附带单字回退）、HTML 安全转义 `<mark>` 高亮片段以及 PDF 页码定位。
- **本地混合向量检索（Hybrid Search）**：基于 SQLite BLOB `float32` 向量与倒数排名融合（RRF），默认融合关键词 BM25 与语义相似度得分，并提供每条命中结果的**可解释性说明（Explanation）**。
- **检索模式与历史**：支持 `hybrid` / `keyword` / `semantic` 三种模式切换；支持开关控制的检索历史记录（上限 200 条，支持 CSRF 保护的一键清空）。

### 3. 本地离线 OCR 与多格式解析
- **多格式内容提取**：支持 PDF（`pypdf` 分页提取 + 扫描版检测）、Markdown、TXT、图片（`Pillow` + EXIF + 缩略图缓存）以及常见代码文件（`.py` / `.c` / `.cpp` / `.js` / `.ts` / `.json` 等）。
- **本地 CPU RapidOCR 流水线**：基于 `rapidocr-onnxruntime` + `pypdfium2` 在独立可回收子进程中按需运行，支持图片与扫描版 PDF 文本识别；**v0.2.1 起支持高分辨率手机照片（最高 80MP）自动按比例缩放与 EXIF 方向自动纠正**，识别结果实时写回 FTS5 与向量索引。

### 4. 资产治理与系统可靠性
- **统一优先级任务中心**：单 Worker 异步队列，支持扫描、重索引、去重、向量化、OCR 等任务优先级调度，支持暂停/恢复与服务重启恢复。
- **SHA-256 重复文件分析**：按内容哈希精准识别重复资产，展示可回收空间统计并支持报告导出。
- **SQLite WAL 在线热备与恢复**：支持一键创建数据库备份、完整性校验（`verify`）与带恢复前快照保护的一键恢复（`restore`）。
- **AI 模型注册表与存储状态面板**：统一管理本地 OCR / 向量模型启用状态，实时监控各数据源磁盘容量与健康状态。
- **Linear 风格现代化 Web UI**：基于 React + TypeScript + Tailwind 构建，支持深色/浅色主题及键盘快捷键（`Ctrl+K`、`/`、`Esc`）。

---

## 项目目录结构

```text
LifeVault/
├── backend/       # FastAPI + SQLAlchemy + Alembic + SQLite WAL/FTS5 + RapidOCR
├── frontend/      # React + TypeScript + Vite + Tailwind（Linear 风格界面）
├── docs/          # 架构设计、API 规范、数据库、安全、检索、部署与 QA 验收报告
├── tests/         # 独立 QA、安全、性能与容器集成测试套件
├── compose.yaml   # 生产级 Docker Compose 配置（非 root 运行，读写分离挂载）
└── .env.example   # 环境变量配置模板
```

---

## 快速开始

### 方式一：Docker Compose 部署（推荐）

```bash
git clone https://github.com/AM1100/LifeVault.git
cd LifeVault
cp .env.example .env
```

按需编辑 `.env`：
1. 设置强密码 `LIFEVAULT_ADMIN_PASSWORD`；
2. 将 `LIFEVAULT_HOST_ASSETS_DIR` 指向你的只读归档目录（容器内挂载为 `/vault:ro`）；
3. 将 `LIFEVAULT_HOST_UPLOADS_DIR` 指向可写上传收件箱目录（容器内挂载为 `/vault-uploads:rw`）；
4. 若部署在 HTTPS 反向代理后，设置 `LIFEVAULT_COOKIE_SECURE=true`（纯局域网 HTTP 访问保持 `false`）。

启动服务：

```bash
docker compose up -d --build
```

浏览器访问 `http://127.0.0.1:5173`（或你配置的 `LIFEVAULT_WEB_PORT`），使用配置的管理员账号密码登录，在 **设置 → 数据源** 中添加 `/vault` 即可触发首次增量扫描。

### 方式二：本地开发模式（不使用 Docker）

> 提示：后端通过 `os.getenv` 直接读取环境变量，使用 `env` 传入可同时兼容 `bash` 与 `fish`。

**终端 1 — 启动后端（`:8000`）：**

```bash
cd backend
uv sync
env LIFEVAULT_DATA_DIR=./data LIFEVAULT_DB_PATH=./data/lifevault.db uv run alembic upgrade head
env LIFEVAULT_ENV=development \
    LIFEVAULT_COOKIE_SECURE=false \
    LIFEVAULT_DATA_DIR=./data \
    LIFEVAULT_DB_PATH=./data/lifevault.db \
    LIFEVAULT_THUMBNAIL_DIR=./data/thumbnails \
    LIFEVAULT_ALLOWED_ROOTS=/path/to/your/assets \
    LIFEVAULT_ADMIN_USERNAME=admin \
    LIFEVAULT_ADMIN_PASSWORD=change-me-dev-pass \
    uv run uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

**终端 2 — 启动前端（`:5173`）：**

```bash
cd frontend
npm install
npm run dev -- --host 127.0.0.1 --port 5173
```

访问 `http://127.0.0.1:5173` 即可开始使用。

---

## 版本演进

- **`v0.1.0`**：基础架构、只读数据源、增量索引、SQLite FTS5 + `jieba` 中英文检索、Linear 风格前端与 Docker Compose 部署。
- **`v0.1.1`**：读写分离安全文件上传（`POST /api/v1/assets/upload`）与上传后自动索引。
- **`v0.1.2`**：上传收件箱资产安全删除（单条/批量），只读归档源强制保护。
- **`v0.2.0`**：Alembic `0002`/`0003` 迁移、外接硬盘空目录熔断、统一优先级任务中心、SHA-256 重复文件检测、SQLite WAL 在线备份与恢复、AI 模型注册表、混合向量检索（RRF + 命中解释）、检索历史与本地 RapidOCR 流水线。
- **`v0.2.1`**：修复高分辨率手机照片（>12MP）OCR 拒识问题，新增安全自动缩放（长边 2400px，防炸弹上限 80MP）与 EXIF 方向自动纠正；完善中文文档。
- **`v0.2.2`**：深度联动 Antigravity CLI (`agy`)，新增宿主机受控 Bridge、Alembic `0004` 迁移、`_inbox/` 托管区安全移动/重名防覆盖/一键撤销、双轨自动归档与待确认智能收件箱、左侧目录树浏览、一句话简介与 AI/手动标签区分。
- **`v0.3.0`**：新增原生飞书个人文件助手（官方 WebSocket 长连接、OpenClash Fake-IP 兼容、单用户白名单、双 ID 幂等与恢复防重放、Alembic `0005`、流式收发与超限链接回退、L0 零模型快捷指令、Bridge `/feishu/intent` & `/feishu/qa` 扩展及设置页「飞书助手」监控面板）。

---

## 文档与测试

- 测试说明：[docs/TESTING.md](docs/TESTING.md)
- 部署与 Debian 12 调优：[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)
- 架构与安全文档：见 [docs/](docs/) 目录
