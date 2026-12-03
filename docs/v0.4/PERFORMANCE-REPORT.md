# LifeVault v0.4.1-rc.1 — 性能与资源报告

> 严格区分 **实际测量（Measured）**、**工程目标（Target）** 与 **未实测（NOT TESTED）**。

## 1. 实际测量数据（Measured）

| 测试项 | 环境 | 实测结果 |
|---|---|---|
| 后端全量自动化测试（258 用例，含并发/故障注入/迁移） | 开发机（CachyOS / Ryzen 7 7840H） | **258 passed in 112.41s** |
| 前端全量单测（5 文件 / 14 用例） | 开发机 | **14 passed in 1.58s** |
| 前端生产构建（`tsc -b && vite build`） | 开发机 | **1.94s**（新页面懒加载 chunk 4.3–12.7 kB） |
| Hydrogen L2 (`gemini-4-hydrogen-low`) 104 样本真实推理 | Debian 12 小主机（i3-8140U / 8GB） | **模型 P50 6,685 ms / P95 10,104 ms**；平均输出 450.9 tok / Thinking 302.9 tok（较 Medium 降 49.4% / 59.1%） |
| Hydrogen L3 (`gemini-4-hydrogen-medium`) 104 样本真实推理 | Debian 12 小主机（i3-8140U / 8GB） | **模型 P50 8,305 ms / P95 13,825 ms**；平均输出 890.8 tok / Thinking 740.3 tok |
| L0 快捷指令 `agy` 调用次数 | 后端单测 + 104 样本基线 | **0 次** |
| Debian 12 小主机 Docker 真实构建与空闲容器内存 | Debian 12 小主机（`192.168.2.231`） | **`lifevault-backend` 218 MiB / 1.5 GiB (CPU 1.10%) + `lifevault-frontend` 5.10 MiB / 128 MiB = ~223 MiB**（远低于 `≤ 350 MiB` 目标） |

## 2. 工程目标与目标硬件待测项（Target / NOT TESTED）

| 指标 | 工程目标（i3-8140U / 8GB RAM） | 当前状态 |
|---|---|---|
| 基础服务全栈空闲内存（容器 + Bridge + 子进程） | ≤ 350 MB | **NOT TESTED**（尚未部署至生产小主机） |
| 轻量任务运行内存 | ≤ 700 MB | **NOT TESTED** |
| 重型 OCR / Embedding 峰值内存 | ≤ 1.5 GB | **NOT TESTED** |
| L0 快捷指令内部处理 P95 / 常规 API P95 | ≤ 200 ms | **NOT TESTED**（待目标机压测） |
| 纯关键词搜索 P95 / 预热混合搜索 P95 | ≤ 100 ms / ≤ 1,000 ms | **NOT TESTED** |
