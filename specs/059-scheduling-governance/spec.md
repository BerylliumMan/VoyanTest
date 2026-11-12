# 059 并行与分片调度治理

## 背景
051–055 已支持 API 并发、UI worker 与多客户端分片，但并发度只受单个批次内的 semaphore 限制：多个批次同时运行会叠加超出全局容量；项目之间可能互相挤占；UI worker 未受统一上限保护；分片按用例数量连续切块，长用例可能集中到同一分片。

## 用户故事
### US1 全局与项目并发上限（P1）
作为平台运维，我可以限制整个 worker 同时执行的 API 用例数（默认 16）和单项目并发（默认 8，项目可覆盖 1–64），多个批次并行时不会突破上限，也不会让一个项目占满全局额度。

### US2 UI worker 资源保护（P1）
作为运维，我可以设置 `ui_workers_max`（默认 4）；请求的 `ui_workers` 超过上限时自动收敛，避免一次拉起过多 Chromium 实例。

### US3 分片负载均衡（P1）
作为测试负责人，我提交多客户端分片时，平台按近 90 天已通过 run 的平均耗时做 LPT 分配：长用例优先落到当前负载最小的分片，片内保持原顺序；无历史耗时时退回连续切块。

## 功能需求
- FR-001 `ApiGovernor`：同一事件循环内共享；按「项目 semaphore → 全局 semaphore」顺序获取，释放逆序；全局默认 16，项目默认 8。
- FR-002 项目级 `projects.max_concurrency`（nullable，1–64）；为空用全局 `project_api_concurrency`；通过 `PUT /api/projects/{id}` 设置。
- FR-003 API 并发执行逐例获取 governor 许可；批次内 `concurrency` 仍生效。
- FR-004 `ui_workers` 有效值 = min(请求值, `ui_workers_max`)；仍限制在 1–8。
- FR-005 分片切分支持 `durations`：LPT 分配 + 片内按原下标排序；`shard_plan.strategy` 为 `duration_lpt` 或 `contiguous`。
- FR-006 历史耗时查询失败时静默退回连续切块，不影响执行。
- FR-007 配置：`global_api_concurrency=16`、`project_api_concurrency=8`、`ui_workers_max=4`、`shard_duration_balance=True`。

## 非目标
- 不做跨进程/多 uvicorn worker 的全局配额（当前部署 `APP_WORKERS=1`）。
- 不做运行时任务窃取；分片仍以「整片派发给客户端」为粒度。
- 不改分批调度器与队列持久化。

## 验收
- 单测：全局并发峰值 ≤ 上限；两项目各自项目上限生效；LPT 负载差 ≤ 1 且长用例分属不同分片。
- 真机：项目 `max_concurrency=1` 时两条 2s API 用例 started_at 相差 >2s；恢复 null 后并发恢复。
- 真机：两客户端分片批次 `shard_plan.strategy=duration_lpt`，两片均通过。
