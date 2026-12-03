# LifeVault v0.4 Automation — 风险登记册（Risk Register）

| ID | 风险描述 | 严重级别 | 缓解与硬性护栏 | 验证阶段 |
|---|---|---|---|---|
| **R-01** | **v0.3 旧流水线与 v0.4 规则引擎双轨并存导致重复归档或重复发送飞书回执** | Critical | 明确切换执行入口：上传/飞书入库统一只发 `asset.received` 事件，移除旧直连入队；动作层使用 `UNIQUE(event_id, rule_id, rule_version, action_index)` 幂等键 | Phase 2 & 3 |
| **R-02** | **自动化规则循环触发或恶意正则导致 8GB 小主机 CPU/队列打满** | High | 限制单事件最大动作数（8）、最大事件传播深度（2）、循环检测、冷却与最大执行次数；禁止 `eval`/JS/Shell，正则限制长度（≤128）与输入长度（≤1024） | Phase 2 |
| **R-03** | **跨文件系统归档或崩溃时文件丢失/半截文件覆盖原文件** | Critical | `asset_operations` 状态机持久化意图；跨盘先复制至目标临时文件→校验大小与 SHA-256→`fsync`→无覆盖提交→更新 DB→校验后才清理托管区源文件；未知状态进 `RECOVERY_REQUIRED`，绝不盲删 | Phase 5 |
| **R-04** | **撤销操作覆盖已被用户修改的文件或原路径新文件** | High | 撤销前强制校验当前文件存在、SHA-256 未变、原路径无占用、挂载正常；任一冲突返回 `409 OPERATION_UNDO_CONFLICT` 转人工处理 | Phase 5 |
| **R-05** | **外接硬盘掉线或同路径挂载另一块硬盘导致误删索引或错归档** | Critical | 结合挂载设备标识（`st_dev`）与 `.lifevault-source` 哨兵校验设备身份；掉线即暂停扫描/写入并 100% 保留索引与资产；换盘不匹配拒绝自动视为原源 | Phase 6 |
| **R-06** | **飞书主动告警在阈值边界抖动或超时重发导致刷屏** | High | Transactional Outbox + `dedup_key` + 冷却（60m）+ 静默时段（23:00–08:00）+ 空间迟滞；超时标记 `DELIVERY_UNKNOWN`，有限重试绝不无限重发 | Phase 6 |
| **R-07** | **后台自动 AI 整理耗尽订阅额度，阻塞用户飞书查询** | High | 严格区分「用户主动预算」与「后台自动预算」（默认后台 L2 50 次/日、L3 10 次/日），并发=1 + 熔断（3 次失败冷却 5m）；预算耗尽转 `PENDING_REVIEW` | Phase 4 |
| **R-08** | **敏感文件未经授权被外发至外部模型** | Critical | `ai_data_policy` 显式授权分级（`deny`/`metadata_only`/`snippet`/`explicit_once`）+ 敏感文件名/路径黑名单强制拦截自动外发 | Phase 4 |
| **R-09** | **测试意外读取生产 `.env`、写入 `/vault` 或发真实飞书消息** | Critical | `AGENTS.md` 永久纪律 + `conftest.py` 启动环境隔离检查（检测路径重合或真实密钥立即中止）+ 全量 Fake/Mock 飞书与 Bridge | Phase 1 & 8 |
| **R-10** | **可选依赖（飞书/agy）异常导致容器健康检查失败并无限重启** | Medium | 公开 `/api/v1/health` 仅检查核心后端与 SQLite；依赖状态通过 `/api/v1/health/overview` 分离为 `DEGRADED` | Phase 6 |
| **R-11** | **LifeVault 自身完全宕机时无法依靠内部监控发出飞书告警** | Medium | 明确记录为已知系统边界（文档与 UI 均诚实披露），不宣称实现独立外部宕机告警 | Phase 6 & 8 |
