# LifeVault v0.4.1-rc.1 — 部署与分级灰度升级指南

> **重要纪律**：遵循 `/home/yang/0.4.md` §12，**严禁未经项目所有者明确授权自动部署至生产小主机**。上线前必须完成独立环境验证与一致热备。

---

## 1. 升级前强制检查清单（生产 Debian 12 小主机）
1. 记录当前运行镜像 ID 与版本号（`GET /api/v1/health`）。
2. 检查 `.env` 权限确认为 `600`（`chmod 600 .env`），确认不含未授权公网端口或特权挂载。
3. 使用内置热备或 `sqlite3 .backup` 创建一致性 SQLite 备份，并在独立副本上执行 `PRAGMA integrity_check` 与 `0006 → 0007` 演练迁移。
4. 备份当前 `compose.yaml` 与 `/etc/lifevault/agy-bridge.env`（不修改宿主机 `/root/.gemini/` 全局 `agy` 配置）。
5. 记录当前待执行队列任务，暂停具有文件副作用的自动化规则。
6. 确认同机其他服务（含 Emanon 等）不受端口、资源或配置影响。
7. 获得项目所有者明确授权后执行升级。

---

## 2. 标准 Docker Compose 升级步骤
```bash
git fetch origin
git checkout v0.4.1-rc.1   # 或正式 tag v0.4.1
docker compose build
docker compose up -d
```

升级后核验：
- `GET /api/v1/health` → `{"status":"ok","version":"0.4.1-rc.1","db":"ok","fts5":true}`
- `GET /api/v1/health/overview` → 检查各服务状态、存储挂载身份、AI 预算与最近备份
- `GET /api/v1/automations/rules` → 确认 8 条内置模板默认处于 `disabled` / `dry_run` 状态

---

## 3. 新自动化规则四批灰度启用顺序
升级后**禁止一次性启用全部具有文件副作用的规则**，按以下顺序逐批验证启用：
1. **第一批**：健康监控、统计、基础索引等无文件移动副作用的规则；
2. **第二批**：Inbox 待处理超时提醒、磁盘告警、每日资产简报（L0，默认 `20:30`）；
3. **第三批**：AI 整理建议（仅生成建议并写入待确认队列，不自动移动）；
4. **第四批**：经用户明确授权的托管区自动归档规则（先用 Dry-run 演练确认命中准确后再切为实跑）。
