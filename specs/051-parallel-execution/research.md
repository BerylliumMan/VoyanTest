# Research: 并行执行与自动分片

## R1 批次类型判定

`_orchestrator.py` 在预创建 run 时已加载 `case_kinds`（`:987-1000`），`all_api` 与 `has_ui` 已存在。并发只对 `all_api=True` 生效；混合批次保持串行循环，避免 UI 与 API 交错写库/抢浏览器。**决策**：不为混合批次做并发，收益小、语义复杂。

## R2 数据库会话

`run_batch_test_cases` 当前用单一 `batch_db` 跑完整批。并发用例若共享 session 会触发 `InvalidRequestError`/事务串扰。**决策**：调度层保留 `batch_db` 只做批次/停止/统计；每个并发用例 `async with AsyncSessionLocal() as db`，把 `db` 传给 `run_api_case_server`。写回 run 记录的代码在 `run_api_case_server` 内，需确认其 `commit` 行为（现状单例调用时由外层 commit，迁移时逐例 commit）。

## R3 锁解耦

`BrowserPool.project_lock(project_id)` 在 `_orchestrator.py:925` 包住整批。**决策**：先判定 `all_api`；仅当 `has_ui` 时获取锁。API 批次完全不碰浏览器池。UI worker 池把 key 从 `project_id` 扩展为 `(project_id, slot)`，slot 0 默认与旧行为一致。

## R4 并发调度器

用 `asyncio.Semaphore(n)` + `asyncio.gather(..., return_exceptions=True)`；结果按 `precreated_runs` 下标回填，保证报告顺序。停止：每个任务开始前检查 `execution_control.is_stopped(batch_id)`；停止时把未开始的任务标记 cancelled，不等待运行中的任务无限期（复用现有 `cancel_remaining_batch_runs`）。

## R5 并发度来源

新增 `settings.batch_api_concurrency=4`（env `BATCH_API_CONCURRENCY`，1–32）；`BatchRunRequest.concurrency` 可覆盖（校验 1–32，非法 422）。批次写入 `parallelism=实际值` 供报告展示。

## R6 客户端分片

现状：`batch_run_client` 把整个批次交给一个 agent；`agent/manager.py` 每 agent 串行。**决策**：分片在平台侧完成——按 `shard_count` 把 `case_ids` 切块，每块调用一次客户端派发（同一批次上下文），`test_runs.shard_index`/`worker_label` 标记；平台聚合。掉线：分片级别 try/except，超时后标记该分片 failed，其他分片继续。为控制复杂度，v1 只支持 `case_kind != api`（UI/functional），API 分片由服务端并发覆盖。

## R7 UI worker 池

`BrowserPool._instances: dict[int, manager]` → `dict[tuple[int,int], manager]`，`project_lock(project_id, slot=0)` 兼容旧调用（默认 0）。`ui_workers>1` 时把 precreated_runs 按轮询分到 slot 0..n-1，每个 slot 一个 `asyncio.Task` 串行消费自己的队列；失败分类/停止复用同一批 DB 记录。默认 1 时走原路径，零行为变化。

## R8 兼容性

新增字段全部可空；请求参数全部可选；`ui_workers=1`、`shard_agents=false`、`concurrency=4` 时 API 批次比现状更快但结果一致；UI 批次行为不变。
