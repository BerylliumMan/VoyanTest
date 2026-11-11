# Implementation Plan: 并行执行与自动分片

**Branch**: `051-parallel-execution` | **Date**: 2026-11-11 | **Spec**: specs/051-parallel-execution/spec.md

## Summary

把 `run_batch_test_cases` 从「整批串行 + 项目锁」拆成三层：

1. **调度层**：决定 all-API / 混合 / UI，选择并发度或分片计划；
2. **执行层**：API 用例按信号量并发（每例独立 DB session），UI 用例按 worker 槽位串行；
3. **聚合层**：统一写回批次统计、失败分类（049）、停止语义。

默认并发 4、UI worker 默认 1、分片默认关闭，保证 050 行为不变。

## Technical Context

- Python 3.11 / FastAPI / SQLAlchemy async / asyncio.Semaphore / TaskGroup（或 gather）
- 现有入口：`app/routers/testcase/execution/_server.py::batch_run_cases`、`core/runner/_orchestrator.py::run_batch_test_cases`
- 现有锁：`core/browser_pool.py::BrowserPool.project_lock(project_id)`（改为按 `(project_id, slot)`）
- 现有客户端：`agent/manager.py`（每 agent 一把运行锁）、`app/routers/testcase/execution/_client.py`
- 配置：`app/config.py`（新增 `batch_api_concurrency`、`ui_workers`、`batch_shard_agents`）
- 数据库：`run_batches.parallelism/shard_count/shard_plan`、`test_runs.worker_label/shard_index`（启动幂等 DDL）
- 测试：`tests/unit/test_parallel_execution.py`、`tests/contract/test_parallel_execution_api.py`

## Constitution Check

- 全部 async，无阻塞调用；
- 不共享 AsyncSession 做并发写（每例新 session）；
- 遵守 AGENTS.md：无裸 except、日志完整、selectinload；
- 兼容优先：默认参数下行为与 050 一致。

## Project Structure

```
core/runner/_orchestrator.py       # 调度/并发/分片入口
core/runner/_parallel.py           # 新增：信号量调度器、结果聚合
core/browser_pool.py               # (project_id, slot) 锁与实例
app/routers/testcase/execution/_server.py  # batch-run 参数透传
app/routers/testcase/execution/_client.py  # 分片下发
app/config.py                      # 并发配置
app/models/batch.py                # 批次字段
app/models/testcase.py             # run 字段（如无则放 batch.py 中 TestRun）
app/main.py                        # 幂等 DDL
tests/unit/test_parallel_execution.py
tests/contract/test_parallel_execution_api.py
frontend/src/pages/reports/index.tsx  # 并发/分片标识（可选）
```

## Phases

- Phase 0：spec/plan/research/data-model/contracts（当前）
- Phase 1：API 并发 + 锁解耦（T006–T015）
- Phase 2：多客户端分片（T016–T021）
- Phase 3：UI worker 池（T022–T026，默认关闭）
- Phase 4：回归、真机、镜像、提交（T027–T032）

## Complexity Tracking

| 决策 | 风险 | 缓解 |
|---|---|---|
| 并发写批次统计 | 批次状态竞争 | 每例独立 session；批次级汇总单点写 |
| 停止语义 | 并发任务漏停 | 启动前检查 stopped；停止时 cancel 未完成任务 |
| 客户端分片 | 掉线导致悬挂 | 分片超时 + 失败落库；不阻塞其他分片 |
| UI worker | 登录态/资源竞争 | 默认 1；文档标注需独立账号/init |
