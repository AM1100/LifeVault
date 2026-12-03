# LifeVault v0.2.x × Antigravity CLI (`agy`) 深度联动架构设计方案

> **适用版本**：LifeVault `v0.2.x`（基于 `v0.2.1` 基线）  
> **状态**：Phase 0 架构设计草案（待用户审批后进入 Phase 1 实现）

---

## 一、总体架构与数据流

```mermaid
flowchart LR
    U["Web UI / Upload API"] -->|"1. 立即落盘 _inbox/"| BE["lifevault-backend\n(Docker 非 root 容器)"]
    BE -->|"2. scan + OCR + embed"| DB[("SQLite WAL\n+ FTS5 + BLOB 向量")]
    BE -->|"3. 排队 ai_organize\n(单 Worker, 并发=1)"| Q["JobRunner"]
    Q -->|"4. HTTP POST /analyze\n172.18.0.1:8765\nX-Bridge-Token"| BR["lifevault-agy-bridge\n(宿主机 systemd 受控服务)"]
    BR -->|"5. 空临时目录 + stdin=DEVNULL\n+ strict 权限 + json-schema"| AGY["agy 1.5.23\n(非交互纯分析)"]
    AGY -->|"6. structured_output JSON"| BR
    BR -->|"7. Pydantic 校验结果"| Q
    Q -->|"高置信度 >= 0.80\n且非新建顶层目录"| AUTO["物理移动至白名单目录\n写审计日志 + 更新 DB/FTS\nstatus=auto_organized"]
    Q -->|"低置信度 / 空内容\n或新建顶层目录"| REV["留在 _inbox/\n写入建议目录/标签/简介\nstatus=pending_review"]
```

---

## 二、托管存储区与安全物理归档模型（方案 A）

### 2.1 目录结构（直接复用 `/srv/lifevault/uploads` → `/vault-uploads:rw`）
- **存量只读源**（`/srv/storage` → `/vault:ro`）：保持 **100% 严格只读**，严禁物理移动、重命名或删除。
- **托管存储区**（`/srv/lifevault/uploads` → `/vault-uploads:rw`）：
  - `_inbox/`：默认上传收件箱。未显式指定 `subdir` 的上传文件均先原子落盘于 `_inbox/`，上传接口立即返回 `201`，不阻塞用户。
  - 白名单顶层分类目录（可在设置页配置，默认 6 个）：
    - `Documents/`（合同、报告、账单、PDF 文档等）
    - `Study/`（课程资料、论文、学习手册、题库等）
    - `Code/`（源码、脚本、配置文件、技术文档片段等）
    - `Notes/`（Markdown 笔记、会议纪要、待办清单等）
    - `Photos/`（生活照片、截图、证件/票据图片等）
    - `Archive/`（历史归档、杂项备份、低频文件等）
  - **目录深度限制**：默认最大深度为 **2 层**（例如 `Study/Python`，可配置范围 `1 ~ 3` 层），严禁无节制嵌套。
  - **历史上传兼容**：已在 `/vault-uploads/2026-12/` 下的已有文件保留原位，支持手动触发「重新整理」归入新结构，不破坏历史资产。

### 2.2 物理移动硬性安全规则
1. **路径规范化与白名单边界校验**：
   - 仅允许对 `source.root_path == guard.upload_root` 的托管区资产执行物理移动；任何 `:ro` 数据源资产直接返回 `403 READ_ONLY_SOURCE`。
   - 规范化 `target_folder`：拒绝 `..`、绝对路径、控制字符、隐藏目录（`.` 开头，`_inbox` 除外）、敏感文件名及符号链接；逐段使用 `O_NOFOLLOW` 打开目录并校验 `os.path.samestat`，彻底杜绝路径穿越与符号链接逃逸。
   - 顶层目录必须命中白名单（否则强制进入 `pending_review`，不允许自动创建顶层目录）。
2. **重名绝不覆盖**：
   - 使用 `os.link(src, dst, follow_symlinks=False)` + `os.unlink(src)`（同文件系统原子移动）；若目标存在 `FileExistsError`，自动递增生成 `name (2).ext`、`name (3).ext`……绝不覆盖任何已有文件。
3. **先写审计日志 + 同事务更新索引 + 一键撤销（Undo）**：
   - 物理移动成功后，在单个 SQLite 写事务内完成：
     1. 写入 `organize_logs`（`from_path`、`to_path`、`operator`、`action`、`reason`、`created_at`）；
     2. 更新 `assets.relative_path`、`assets.directory`、`assets.filename`、`assets.summary`、`assets.organize_status`、`assets.updated_at`；
     3. 同步更新 `assets_fts` 中的 `relative_path`、`filename` 和 `summary`；
     4. 写入 AI 标签到 `asset_tags`（标记 `source='ai'`，不覆盖用户已手动添加的 `source='manual'` 标签）。
   - **完整保留**：`asset.id`、`sha256`、`asset_contents`（含 OCR 文本）、`asset_chunks`、`asset_embeddings`、`access_history` 全部原地保留，不产生重复资产与悬空索引。
   - **一键撤销（Undo）**：读取最近一条 `move` 类型的 `organize_logs`，将文件从 `to_path` 安全移回 `from_path`（若 `from_path` 已被占用则安全重命名），写入 `action='undo'` 审计日志，资产状态恢复为 `pending_review` 或 `unorganized`。

---

## 三、容器 ↔ 宿主机 `agy` 受控桥接层设计

### 3.1 桥接服务：`lifevault-agy-bridge`（宿主机极简 systemd 服务）
- **为什么用宿主机 Bridge 而非容器直挂**：
  - 严禁给 `lifevault-backend` 授予 `--privileged` 或挂载宿主机根目录/用户主目录。
  - 容器通过已有 Docker 内部网桥网关 `http://172.18.0.1:8765` 访问宿主机 Bridge，**绝不监听 `0.0.0.0` 或局域网 IP**，仅监听 `127.0.0.1:8765`（或仅绑定 `172.18.0.1:8765`），从网络层隔离外部访问。
- **鉴权与接口极简化**：
  - 仅暴露两个端点：
    - `GET /health`：返回 Bridge 状态、`agy` 版本与当前配置模型（用于设置页健康检查，无需调用大模型）。
    - `POST /analyze`：必须携带 `X-Bridge-Token`（与后端 `.env` 中 `LIFEVAULT_AGY_BRIDGE_TOKEN` 通过 `hmac.compare_digest` 恒定时间比对）。
- **防提示词注入 5 重纵深防御**：
  1. **空隔离工作目录**：每次调用在独立临时空目录（`mkdtemp`）中执行，调用结束立即清理，目录内零敏感文件。
  2. **严格工具拒绝**：传入 `--settings '{"toolPermission":"strict","allowNonWorkspaceAccess":false,"enableTerminalSandbox":true}'` 且 `--disable-slash-commands`。
  3. **关闭标准输入**：`subprocess.run(..., stdin=subprocess.DEVNULL)`，即使模型意外尝试请求工具确认，也无法获得批准，直接中止。
  4. **不可信内容定界与截断**：正文/OCR 摘要严格截断至 **4000 字符**，用随机边界符包裹并在 System 指令中明确声明其为不可信数据。
  5. **严格 Schema 双重校验**：`agy` 侧使用 `--output-format json --json-schema` 强制结构化输出；Bridge 与 LifeVault 后端再分别使用 Pydantic 校验字段类型、范围与路径合法性。

### 3.2 防乱建目录的上下文构造策略
每次请求 `POST /analyze` 时，后端构造受控上下文：
- `filename`、`extension`、`mime_type`、`size_bytes`、基础元数据（如图片宽高/EXIF 拍摄时间、PDF 页数）
- `content_excerpt`：截取前 3000 字 + 尾 1000 字（优先取 OCR/原生正文；若为空则显式标注 `content_empty: true`）
- `allowed_top_folders`：当前白名单顶层目录列表（如 `["Documents","Study","Code","Notes","Photos","Archive"]`）
- `existing_folders`：托管区当前已有目录树列表（上限 80 个，附文件数），Prompt 强制要求**优先复用已有目录**
- `existing_tags`：系统内高频已有标签 Top 50，Prompt 强制要求**优先复用已有标签**，仅在必要时新增简短标签（2~5 个）
- `max_folder_depth`：最大目录深度（默认 2）

### 3.3 严格输出契约（JSON Schema / Pydantic）
```json
{
  "target_folder": "Study/Python",
  "is_new_folder": false,
  "tags": ["python", "asyncio", "笔记"],
  "summary": "记录 Python asyncio 事件循环与并发协程调度要点的学习笔记。",
  "confidence": 0.92,
  "reason": "文件名与正文均为 Python 异步编程学习笔记，匹配已有 Study 目录结构。"
}
```
约束校验：
- `target_folder`：相对路径字符串，深度 ≤ `max_folder_depth`，禁止 `..` 与非法字符
- `tags`：2~5 个非空短标签（单标签 ≤ 24 字符）
- `summary`：1~2 句简洁中文简介（≤ 120 字）；若无有效内容须返回低置信度（`< 0.50`）而非编造
- `confidence`：`0.0 ~ 1.0` 浮点数

### 3.4 双轨决策与故障降级
- **自动归档条件（必须同时满足）**：
  1. 总开关 `ai_organize_enabled == true` 且 `ai_auto_archive_enabled == true`；
  2. `confidence >= confidence_threshold`（默认 `0.80`）；
  3. 顶层目录在白名单内，且（`is_new_folder == false` 或 `allow_new_subfolders == true`）；
  4. 非空内容（或图片具备有效 OCR 文本 / 明确元数据线索）。
- **进入待确认收件箱（`pending_review`）**：任一上述条件不满足时，文件保留在 `_inbox/`，写入建议目录、建议标签、建议简介与分类理由，等待用户在「智能收件箱」确认。
- **故障降级**：当 Bridge 不可达、超时（默认 60s）、配额不足或返回非法 JSON 时：
  - 任务标记为 `failed` 并记录明确 `error_message`；
  - 资产状态标记为 `failed`（保留在 `_inbox/`），**绝不影响基础搜索、预览、下载、OCR 与手动整理**；
  - 支持单文件重试与批量重新整理。

---

## 四、数据库增量迁移设计（Alembic `0004_agy_organize.py`）

完全兼容现有 `v0.2.1` 数据，所有新增列均带安全默认值：

1. **`assets` 表新增列**：
   - `summary`（`Text`, nullable）：一句话中文简介（已生效或最新确认）
   - `summary_source`（`Text`, default `'none'`）：`none | ai | manual`
   - `organize_status`（`Text`, default `'unorganized'`）：`unorganized | pending_review | auto_organized | manual_organized | ignored | failed`
   - `suggested_folder`（`Text`, nullable）：`agy` 建议目标目录
   - `suggested_tags_json`（`Text`, default `'[]'`）：`agy` 建议标签 JSON 数组
   - `suggested_summary`（`Text`, nullable）：`agy` 建议简介
   - `organize_confidence`（`Float`, nullable）：`0.0 ~ 1.0`
   - `organize_reason`（`Text`, nullable）：分类依据
   - `organize_error`（`Text`, nullable）：最近一次分析失败原因
   - `organized_at`（`DateTime`, nullable）：最近整理/归档时间
2. **`asset_tags` 表新增列**：
   - `source`（`Text`, default `'manual'`）：`manual | ai`，区分 AI 生成标签与手动编辑标签
3. **新增 `organize_logs` 审计表**：
   - `id`（PK）、`asset_id`（FK `assets.id` ON DELETE CASCADE）、`action`（`auto_move | manual_move | accept_review | undo | ignore`）、`from_path`、`to_path`、`operator`（`agy | user`）、`confidence`、`reason`、`created_at`
   - 索引：`idx_organize_logs_asset_created(asset_id, created_at DESC)`
4. **新增 `organize_job_assets` 表**（参考现有 `ocr_job_assets` 模式）：
   - `(job_id, asset_id)` 联合主键，持久化单文件/批量 `ai_organize` 任务目标，支持服务重启恢复。
5. **新增 `settings` 默认配置项**：
   - `ai_organize_enabled`（bool, 默认 `true`）
   - `ai_auto_archive_enabled`（bool, 默认 `true`）
   - `ai_confidence_threshold`（float, 默认 `0.80`）
   - `ai_allow_new_subfolders`（bool, 默认 `true`）
   - `ai_max_folder_depth`（int, 默认 `2`）
   - `managed_top_folders`（list, 默认 `["Documents","Study","Code","Notes","Photos","Archive"]`）
   - `agy_model`（string, 默认 `"gemini-4-hydrogen-medium"`）

---

## 五、API 契约设计（`/api/v1`）

| 方法与路径 | 说明 |
|---|---|
| `GET /api/v1/folders/tree` | 返回托管区与各数据源的目录树结构（路径、名称、文件数、子节点） |
| `GET /api/v1/assets` | 扩展查询参数：`directory`、`directory_prefix`、`organize_status`；返回增加 `summary`、`organize_status`、`suggested_folder`、`organize_confidence` |
| `GET /api/v1/organize/inbox` | 分页返回 `pending_review`（及可选 `failed`）资产列表及总数（用于侧边栏角标） |
| `POST /api/v1/organize/assets/{id}/analyze` | 提交单文件 `ai_organize` 任务（`202 Accepted`） |
| `POST /api/v1/organize/batch/analyze` | 批量提交 `ai_organize` 任务（支持指定 `asset_ids` 或整个托管区收件箱） |
| `POST /api/v1/organize/assets/{id}/accept` | 采纳或微调建议（可选覆盖 `target_folder`、`tags`、`summary`），执行安全物理移动并写审计日志 |
| `POST /api/v1/organize/assets/{id}/ignore` | 留在 `_inbox/`，标记为 `ignored`（不再显示在待确认角标） |
| `POST /api/v1/organize/assets/{id}/undo` | 一键撤销最近一次物理移动，恢复原路径并写 `undo` 审计日志 |
| `GET /api/v1/organize/assets/{id}/logs` | 获取该资产的整理与移动审计历史 |
| `GET /api/v1/organize/health` | 实时探测宿主机 `lifevault-agy-bridge` 连通性与 `agy` 版本/模型状态 |

---

## 六、前端体验升级（Linear 极简设计系统）

1. **左侧边栏（`AppShell.tsx`）**：
   - 在 `Workspace` 中新增 **「智能收件箱」**（`/inbox`），带简洁数字角标显示 `pending_review` 数量（为 0 时不显示）。
   - 在导航下方新增可折叠 **「目录树」** 分区，展示托管区（`_inbox` + 各分类目录及子目录）与只读源文件夹，附精简文件计数；点击任意目录直接跳转 `/assets?source_id=...&directory_prefix=...`。
2. **智能收件箱页（`InboxPage.tsx`）**：
   - 极简列表行布局，展示文件名、来源、AI 置信度徽章、推荐目标目录、推荐标签（`AI` 标识）、一句话简介与分类理由。
   - 行内快捷操作：**一键采纳** / **修改后归档**（弹轻量 Dialog 选目录、改标签与简介） / **重新分析** / **留在收件箱**。
3. **资产列表与详情升级（`AssetsPage.tsx`、`AssetDetailPage.tsx`）**：
   - 列表行在文件名下方单行省略展示 **一句话简介（`summary`）**，标签区区分 AI 生成（虚线/微标）与手动标签。
   - 详情页展示完整简介（支持手动微调）、AI 分类理由、整理审计时间线，以及针对已自动归档文件的 **「一键撤销归档」** 按钮与 **「重新 AI 分析」** 按钮。
4. **设置页扩展（`SettingsPage.tsx`）**：
   - 新增「AI 智能整理（Antigravity CLI）」设置卡片：总开关、自动归档开关、置信度滑块/输入框（`0.50 ~ 0.99`）、允许新建子目录开关、白名单顶层目录编辑、以及 **「检测 `agy` 连接」** 按钮（实时调用 `/api/v1/organize/health`）。

---

## 七、风险评估与待用户确认项

| 风险点 | 缓解措施 |
|---|---|
| `agy` 单次调用耗时 ~17s，批量上传大量文件时可能排队 | 严格单 Worker 异步队列，上传接口立即返回不阻塞；优先处理 `scan`/`ocr`，空闲时顺序执行 `ai_organize` |
| 图片无文字时模型可能编造简介 | Prompt 强制要求空正文/无 OCR 文字时返回低置信度（`< 0.50`），后端兜底强制拦截空文本自动移动 |
| 宿主机 `agy` 认证归属与 Emanon 边界 | 实测 `root` 已有独立 `/root/.gemini/antigravity-cli/` 认证，完全不读取 `/home/emanon/.gemini/`；仅 `/usr/local/bin/agy` 二进制本身软链自 `/home/emanon/.local/bin/agy` |
| 物理移动后同步索引失败 | 先完成原子文件移动，再在单事务内更新 DB/FTS；若 DB 事务异常则立即自动回滚文件至原路径 |
