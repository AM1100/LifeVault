# LifeVault v0.1 — Pre-development Environment Audit & Setup Report

- **检查日期**：2026-12-03
- **检查范围**：本机开发环境审计、系统资源与端口排查、项目与测试目录准备、Git 环境检查、技术栈与 SQLite/Docker 可行性验证、Debian 12 部署兼容性评估
- **执行纪律声明**：本次仅执行环境检查、非侵入式准备与验证，**未**开发任何 LifeVault 业务代码，**未**修改或重启任何现有服务（含 Emanon / AionUi 等），**未**执行 `sudo` 或系统升级，**未**扫描用户 Home 目录或访问任何敏感凭据。

---

## 1. 环境概况

### 1.1 系统与硬件信息

| 项目 | 实测结果 | 备注 |
| --- | --- | --- |
| 操作系统 | CachyOS Linux (`rolling`, `ID_LIKE=arch`) | 滚动发行版，软件包版本较新 |
| Linux Kernel | `7.3.6-3-cachyos` (`x86_64`) | 64 位架构 |
| 桌面环境 | **COSMIC** (`Wayland`) | 实际检测为 COSMIC，非预设的 GNOME |
| CPU | AMD Ryzen 7 7840H w/ Radeon 780M Graphics | 8 核 / 16 线程 |
| 内存 / Swap | 14 GiB 总计（可用 8.6 GiB）/ Swap 14 GiB | 充足 |
| 磁盘容量 | `/dev/nvme0n1p2` 473G 总计，已用 59G，**可用 414G（13%）** | 空间非常充足 |
| 当前用户与权限 | `yang`（uid=1000，属于 `wheel` 组，**不在 `docker` 组**） | 具备 sudo 组资格，但未加入 `docker` 组 |
| 当前 Shell | `/bin/fish` | 编写开发脚本时建议显式使用 `#!/usr/bin/env bash` |

### 1.2 开发工具版本

| 工具 | 路径 | 版本 | 管理方式 / 备注 |
| --- | --- | --- | --- |
| Git | `/usr/bin/git` | `2.56.1` | 系统包；全局 `user.name=AM1100`，`user.email=ruperlike@gmail.com` |
| Python | `/usr/bin/python` → `python3.14` | `3.14.10` | 系统包，单一系统版本；需注意与 3.12 部署基线的版本差异 |
| uv | `/usr/bin/uv` | `0.13.10` | 系统包，支持按需下载并锁定 `cpython-3.12.16` |
| Node.js | `/usr/bin/node` | `v26.13.1` | 系统包（未检测到 nvm/fnm/volta/mise） |
| npm / npx | `/usr/bin/npm` | `12.2.3` | 随系统 Node 安装 |
| pnpm | 未安装 | — | 可选；若项目采用 npm 则无需安装 |
| Docker CLI | `/usr/bin/docker` | `29.10.1` | 已安装，但 **daemon 未启动且未开机自启** |
| Docker Compose | `/usr/lib/docker/cli-plugins/docker-compose` | `5.8.1` | V2 插件格式，支持当前 Compose 规范 |
| SQLite | `/usr/bin/sqlite3` & Python `sqlite3` | `3.54.1` | 编译含 FTS5，支持 WAL、外键、`trigram` 与 `unicode61` |
| Zed | `/home/yang/.local/bin/zed` (`zeditor`) | `1.31.0` | 用户本地安装，正常可用 |
| Codex CLI | `/home/yang/.local/bin/codex` | `0.173.0` | 用户本地安装，正常可用 |
| 编译工具链 | `gcc 16.2.1` / `clang 23.1.5` / `make 4.4.1` / `pkg-config` | 已安装 | Pillow 依赖库（`libjpeg`/`libz`/`libfreetype`/`libwebp`/`libpng16`）齐全 |

> **PATH 检查**：`/home/yang/.local/bin` 位于 `/usr/bin` 之前，未发现 Python/Node/Git 的多版本路径冲突。

---

## 2. 检查结果汇总

| 阶段 | 检查项 | 状态 | 详细说明 |
| --- | --- | --- | --- |
| 一 | 系统信息与硬件资源 | **PASS** | x86_64、16 线程、8.6 GiB 可用内存、414G 剩余磁盘，满足开发需求 |
| 一 | Git 与全局身份配置 | **PASS** | Git `2.56.1`，已配置 `user.name` 与 `user.email` |
| 一 | Python & uv | **PASS** | 系统 Python 保持 `3.14.10` 不变；已通过 `uv` 在 `~/Projects/LifeVault` 安装并锁定 **Python `3.12.16`**（`.python-version` = `3.12`），与 Debian 12 容器基线一致 |
| 一 | Node.js & npm | **WARN** | 系统 Node 为 `v26.13.1`（非 LTS），可满足 Vite 要求，但与生产构建常用的 Node 22 LTS 存在版本跨度，需在 `package.json` / Docker 中锁定版本 |
| 一 | Zed & Codex CLI | **PASS** | `zed 1.31.0` 与 `codex-cli 0.173.0` 均已安装且可执行 |
| 一 | Docker CLI & Compose 插件 | **PASS** | Docker `29.10.1` 与 Compose `5.8.1` 已安装 |
| 一 | Docker Daemon 运行状态 | **FAIL** | `docker.service` 状态为 `inactive` / `disabled`，`/var/run/docker.sock` 不存在 |
| 一 | 当前用户 Docker 权限 | **FAIL** | 用户 `yang` 未加入 `docker` 组（`docker:x:951:` 当前无成员），无免 sudo 调用权限 |
| 二 | 磁盘空间与权限读写/删除测试 | **PASS** | 414G 可用；在 `~/LifeVault-Test` 创建并删除测试文件成功 |
| 二 | 本地 Web 服务与 API 回环访问 | **PASS** | 本地 `127.0.0.1` 临时 HTTP 服务启动并成功返回 JSON 响应 |
| 二 | 端口占用检查（3000/5173/8000/8080/9000） | **PASS** | 全部 5 个目标端口均 **FREE**，默认开发端口 Frontend `5173`、Backend `8000` 可直接使用 |
| 三 | 项目与测试目录准备 | **PASS** | 已新建 `~/Projects/LifeVault` 及 `~/LifeVault-Test/{Documents,Photos,Notes,Code}`，并生成 10 份非敏感合成测试文件 |
| 四 | `.gitignore` 准备 | **PASS** | 已在 `~/Projects/LifeVault/.gitignore` 创建完整忽略规则 |
| 四 | 项目目录 `git init` | **PASS** | 已确认无历史仓库，成功执行 `git init -b main`；默认分支为 `main`，**尚未创建初始提交**（待用户审核文件清单后提交） |
| 五 | SQLite 版本 / FTS5 / WAL / 外键 / 中文检索 | **PASS** | 在锁定后的 Python `3.12.16` + SQLite `3.54.1` 下完成中文双字词独立验证：`unicode61` + 分词（`jieba` 模式）可 100% 命中“电机”“极限”“列表”“容器”；`trigram` 原生仅支持 >=3 字，确认主方案为 `jieba` + `unicode61` |
| 五 | Pillow / pypdf / jieba 基础条件 | **PASS** | 系统已具备 `libjpeg`/`libfreetype`/`libwebp`/`libpng`/`zlib` 及 C 编译器；`Pillow` 生成 PNG 与 `pypdf` 解析 PDF 均实测通过 |
| 五 | Docker Volume / Bind Mount / 非 root / 容器网络 | **SKIP** | 因 `docker.service` 未运行且未授权使用 `sudo` 启动，本项跳过，待授权启用 Docker 后验证 |

---

## 3. 需要安装或修复的工具与操作

目前所有核心 CLI 工具均已安装，**没有缺失必须从零安装的基础工具**，但有 **2 项 Docker 配置必须修复**、**2 项运行时版本管理建议优化**：

### 3.1 必须修复（用于 Docker 本地验证与部署联调）

| 问题项 | 为什么需要 | 建议方案 / 命令 | 是否需要管理员权限 |
| --- | --- | --- | --- |
| `docker.service` 未启动 | LifeVault 目标部署方式为 Docker Compose，需在本地验证镜像构建、Volume、Bind Mount 与非 root 运行 | `sudo systemctl enable --now docker.service` | **是（需 `sudo`）** |
| 用户 `yang` 不在 `docker` 组 | 允许当前用户无需 `sudo` 直接执行 `docker` / `docker compose` 命令 | `sudo usermod -aG docker yang`（执行后需重新登录或 `newgrp docker` 生效） | **是（需 `sudo`）** |

### 3.2 建议优化（提升与 Debian 12 环境的兼容性）

| 优化项 | 为什么需要 | 建议版本 | 推荐方式 | 是否需要管理员权限 |
| --- | --- | --- | --- | --- |
| 锁定项目 Python 版本 | 本机系统为 Python `3.14.10`，部分科学计算/解析/旧库（如 `jieba` 生态或 C 扩展）在 3.12 上最稳定，且与容器镜像 `python:3.12-slim-bookworm` 完全一致 | **Python 3.12.x**（如 `3.12.16`） | 在项目初始化时通过 `uv python install 3.12 && uv python pin 3.12` 自动管理，**无需改动系统 Python** | **否** |
| 固定前端构建 Node 版本（可选） | 本机系统为 Node `v26.13.1`（非 LTS）；开发阶段可直接使用，但建议 Dockerfile 使用固定 LTS 镜像构建 | **Node 22 LTS**（Docker 构建阶段使用 `node:22-slim`） | 本地如需与生产完全一致，可后续安装 `fnm` 或 `mise`；否则在 Dockerfile 中固定 `node:22-slim` 即可 | **否** |
| Playwright 浏览器依赖（后续） | 仅在做端到端测试（E2E）时需要 | 随项目 `package.json` 安装 | `npx playwright install chromium`（本机已有 Chromium，后续按需配置） | **否** |

---

## 4. 开发兼容性分析（CachyOS 本机 vs Debian 12 小主机）

### 4.1 环境差异对比

| 维度 | 本机开发（CachyOS Rolling） | 目标部署（Debian 12 Bookworm） | 潜在风险与兼容方案 |
| --- | --- | --- | --- |
| 硬件算力 | Ryzen 7 7840H（8C16T）/ 14GB RAM / 473GB NVMe | **i3-8140U（2C4T）/ 8GB RAM / 128GB SSD** | 算力与内存差距显著，必须从 v0.1 起做并发与内存限流 |
| Python 版本 | 系统 `3.14.10` | Debian 12 原生为 `3.11`，容器内可自由选 `3.12` | **统一采用 Python 3.12**：本地用 `uv` 锁定 3.12，部署用 `python:3.12-slim-bookworm` 镜像，彻底消除宿主机 Python 差异 |
| Node.js & 前端 | 系统 `v26.13.1` | 生产环境**不应**在 Debian 小主机上跑 Vite Dev Server | **多阶段 Docker 构建**：构建阶段用 `node:22-slim` 生成静态产物 `dist/`，运行阶段由 Nginx/Caddy 或 FastAPI 静态托管，内存占用可压至 <30MB |
| SQLite 版本 | `3.54.1` | Debian 12 容器内 `python:3.12-slim-bookworm` 附带 SQLite `3.40.x` | 两者均完整支持 FTS5、WAL、外键与 `trigram`；**避免使用 SQLite 3.45+ 独有语法**，确保向下兼容 Debian 12 的 3.40.x |
| Shell 环境 | `/bin/fish` | `/bin/bash` 或 `/bin/sh` | 所有自动化脚本、Makefile、Dockerfile 统一使用 POSIX `sh` 或 `bash`，不使用 fish 特有语法 |
| 文件挂载权限 | 本机用户 `uid=1000, gid=1000` | Debian 宿主机用户 UID/GID 可能不同 | Docker 容器内采用非 root 用户，支持通过环境变量 `PUID`/`PGID` 或固定 `user: "1000:1000"` 对齐挂载目录读写权限 |

### 4.2 面向低功耗设备（i3-8140U / 8GB RAM / 128GB SSD）的部署建议

1. **Docker Compose 资源限制**：
   - 在 `docker-compose.yml` 中为后端服务设置内存上限（如 `mem_limit: 1g` 或 `1.5g`）、CPU 限额（`cpus: "1.5"`），防止大文件批量解析或缩略图生成拖垮整机。
   - 配置容器日志轮转（`max-size: "10m"`, `max-file: "3"`），避免占满 128GB SSD。
2. **后台索引与任务并发控制**：
   - i3-8140U 为 2 核 4 线程，建议 Watchdog 文件监听 + 后台索引队列限制为 **单 worker（或最多 2 并发）**，批处理每处理 N 个文件后短暂停顿并及时释放内存（尤其是 Pillow 解码大图、pypdf 解析大 PDF 后显式关闭对象）。
   - 对单个 PDF/图片设置合理大小阈值与超时保护，超限文件降级为仅索引元数据。
3. **SQLite 并发与 SSD 寿命优化**：
   - 启用 `PRAGMA journal_mode=WAL;`、`PRAGMA synchronous=NORMAL;`、`PRAGMA busy_timeout=5000;`、`PRAGMA foreign_keys=ON;`。
   - 数据库文件必须挂载在宿主机本地 SSD 卷（Bind Mount 或 Docker Named Volume），**不要放在网络文件系统（NFS/SMB）上**。
   - 索引写操作尽量合并为批量事务（Batch Transaction），减少 128GB SSD 写放大。
4. **中文全文搜索兼容方案**：
   - `jieba` 词典加载约占 50–80MB 内存，应作为全局单例在进程启动或首次检索时懒加载，**切勿在多进程 worker 中重复加载多份**（建议 FastAPI 在小主机上采用单 worker + 异步 I/O，或最多 2 worker 且索引服务独立）。
   - 针对“电机”“极限”“列表”等两字短词，建议采用 **`jieba` 分词后写入 FTS5（`unicode61`）**，或结合 FTS5 `trigram` 做子串兜底（注意 `trigram` 原生对 2 字词需配合分词或 `LIKE` 兜底，因此 `jieba` + `unicode61` 是主方案）。
5. **128GB SSD 存储治理**：
   - 缩略图使用 WebP 格式、限制长边（如 400px/800px）与质量（75–80），显著节省空间。
   - 原始用户资产目录以只读（`:ro`）方式挂载进容器（若 LifeVault v0.1 仅做只读扫描索引），降低误删风险。

---

## 5. 项目准备结果

| 准备项 | 状态 | 详情 |
| --- | --- | --- |
| 项目目录 `~/Projects/LifeVault` | **就绪** | 原先不存在，已安全新建 |
| 测试资料目录 `~/LifeVault-Test` | **就绪** | 已新建 `Documents/`、`Photos/`、`Notes/`、`Code/` 四个子目录 |
| 合成测试文件（10 个） | **就绪** | 全部人工生成，含中英文混合、全文检索关键词及“电机”“极限”“列表”两字短词；`sample-study-note.pdf` 已通过 `pypdf` 文本提取验证，`sample-image.png` 已通过 `Pillow` 生成 |
| `.gitignore` | **就绪** | 已写入 `~/Projects/LifeVault/.gitignore`，覆盖 `.env`、`.venv`、`node_modules`、`*.db`、`data/`、`storage/`、`thumbnails/`、`cache/`、`logs/` 等 |
| Git 全局配置 | **就绪** | `user.name=AM1100`，`user.email=ruperlike@gmail.com` |
| Git 仓库初始化（`git init`） | **就绪（待首提确认）** | 已在 `~/Projects/LifeVault` 执行 `git init -b main`；当前待提交文件仅 3 个（`.gitignore`、`.python-version`、`PRE-DEVELOPMENT-REPORT.md`），不含任何个人资料、数据库或凭据 |
| Python 3.12 锁定（`uv`） | **就绪** | 已安装 `cpython-3.12.16-linux-x86_64-gnu` 并写入 `.python-version` (`3.12`)；系统 `/usr/bin/python3` 仍为 `3.14.10` 未受影响 |
| 目录权限 | **就绪** | `~/Projects/LifeVault` 与 `~/LifeVault-Test` 均为 `drwxr-xr-x yang:yang` |
| 开发端口（`5173` / `8000`） | **就绪** | `3000`、`5173`、`8000`、`8080`、`9000` 均空闲，无需更换默认端口 |
| SQLite FTS5 / WAL / 外键 | **就绪** | SQLite `3.54.1` 全部实测通过 |
| Docker 运行环境 | **未就绪** | CLI 已装，但 `docker.service` 未启动且用户 `yang` 未加入 `docker` 组，需授权后启用并补测容器功能 |

### 已生成的测试文件清单（`~/LifeVault-Test/`）

- `Documents/sample-python-guide.txt`
- `Documents/sample-engineering-note.md`
- `Documents/sample-study-note.pdf`（已验证 `pypdf` 可正常提取文本）
- `Photos/sample-image.png`（640x360 PNG，已通过 Pillow 生成）
- `Notes/python-list.md`
- `Notes/linux-troubleshooting.md`
- `Notes/lifevault-test.txt`
- `Code/example.py`
- `Code/example.c`
- `Code/example.ts`

---

## 6. 最终结论（更新：最后准备完成）

### 1. 最后准备复核结果（7/7 项完成）
1. **uv Python 3.12 锁定**：已安装 `Python 3.12.16` 并写入 `.python-version`（`3.12`），`uv run --no-project python --version` 验证通过；系统 Python 保持 `3.14.10` 未修改。
2. **`.gitignore` 复核**：已确认覆盖 `.env*`（放行 `.env.example`）、`.venv/`、`node_modules/`、`*.db*`/`*.sqlite*`、`data/`、`storage/`、`thumbnails/`、`cache/`、`logs/` 等关键忽略项。
3. **Git 初始化**：已确认无历史 `.git`，完成 `git init -b main`，当前分支 `main`，未执行推送，**暂未执行首次 commit**。
4. **首提前安全检查**：待提交文件仅 3 项（`.gitignore`、`.python-version`、`PRE-DEVELOPMENT-REPORT.md`），零个人数据、零数据库、零密钥凭据。
5. **10 份测试文件完整性**：`~/LifeVault-Test` 下 4 个子目录共 10 份文件全部存在且非空（`10/10 PASS`）。
6. **SQLite FTS5 中文双字词独立验证（Python 3.12.16 / SQLite 3.54.1）**：
   - `unicode61` + 分词模式（模拟 `jieba`）：`电机`（4 hits）、`极限`（4 hits）、`列表`（4 hits）、`容器`（1 hit）、`LifeVault`（3 hits）全部精准命中。
   - `unicode61` 未分词原文对照：`电机` → 0 hits（验证必须使用 `jieba` 分词）。
   - `trigram` 原生 3-gram：`电机`（2 字）→ 0 hits，`流电机`（3 字）→ 1 hit（验证双字词不能依赖原生 `trigram`，应以 `jieba + unicode61` 为主）。
7. **权限与开发端口**：项目与测试目录权限均为 `drwxr-xr-x yang:yang`；`3000 / 5173 / 8000 / 8080 / 9000` 全部空闲。

### 2. 是否可以正式启动三 Agent 开发？
- **开发环境判定：YES（已完全满足 LifeVault v0.1 本地开发条件）**。
- **启动前仅剩 2 个确认点**：
  1. **确认初始提交**：您确认上述 3 个文件清单无误后，可执行 `git add` + `git commit` 完成 `main` 分支首提，作为三 Agent 协作基线。
  2. **检查 3 号队友状态（团队层）**：当前团队成员中，**Gemini（lead）** 正常、**Deepseek（teammate）** 处于 `idle` 就绪状态，但 **Chatgpt（teammate）** 当前状态为 `error`。如需完整三 Agent 并行开发，建议先确认或恢复 Chatgpt 队友状态（或先以 Gemini + Deepseek 双 Agent 启动，待 Chatgpt 恢复后加入）。

### 3. 可以留到后续处理的问题
- **Docker 服务启用与容器验收**：按本次要求未触碰 Docker；留到 v0.1 本地开发完成、进入 Docker Compose 联调前再授权执行 `sudo systemctl enable --now docker.service` 与 `sudo usermod -aG docker yang`。
- **本地 Node 版本管理器 / pnpm / Playwright**：非当前阻塞项，按需后续处理。
- **Debian 12 小主机实机部署验证**：留到 v0.1 MVP 跑通后进行。
