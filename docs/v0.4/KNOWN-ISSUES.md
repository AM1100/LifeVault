# LifeVault v0.4.1-rc.1 — 已知限制与待观测项（Known Issues）

1. **进程内健康监控边界（设计限制）**：LifeVault 自身完全宕机时，无法依靠进程内监控发出飞书告警；此限制已在 [HealthPage.tsx](../../frontend/src/pages/HealthPage.tsx) 与文档中明确披露。
2. **开发机未运行 Docker daemon**：`docker compose build` 与隔离容器启动在本机标记为 `NOT TESTED`，需在开启 Docker 的宿主机或授权部署小主机前执行真实镜像构建验收。
3. **跨文件系统归档双物理盘实测**：已通过 `EXDEV` 注入完整覆盖复制、校验、`fsync` 与恢复路径；真实双物理卷（内置 SSD ↔ 外接硬盘）待目标机挂载外接盘后实测。
4. **3 条既有第三方库弃用警告**：`pytest` 运行中存在 `starlette.testclient` 与 `lark_oapi` 的 3 条既有 DeprecationWarning，不影响功能与稳定性。
5. **前端主包体积提示**：Vite 构建提示 `index.js` 略超 500 kB（gzip 157 kB），新增的 `AutomationsPage` / `ActivityPage` / `HealthPage` / `InboxPage` 均已懒加载拆包（4–13 kB）。
