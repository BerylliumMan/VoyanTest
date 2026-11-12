# 059 实施计划

## 结构
- `core/runner/_governor.py`：`ApiGovernor` + 按事件循环缓存 `get_api_governor`。
- `core/runner/_parallel.py`：`run_api_batch_parallel` 增加 `project_id`，逐例 `async with governor.slot(...)`；读取项目 `max_concurrency`，失败回退全局默认。
- `core/runner/_orchestrator.py`：两处 API 并发调用传 `project_id`；UI worker 读取 `ui_workers_max` 收敛。
- `app/routers/testcase/execution/_client.py`：`_split_shards(items, names, durations)` LPT；新增 `_case_avg_durations`（近 90 天 passed run 平均 duration）。
- `app/models/project.py` / `schemas.py`：`max_concurrency` 列与字段（1–64）。
- `app/main.py` 幂等 DDL + `alembic/versions/059_project_concurrency.py`。
- `app/config.py`：四个配置。
- 测试：`tests/unit/test_scheduler_governance.py`。

## 关键决策
- 先项目后全局，避免项目等待者占用全局名额造成跨项目饥饿。
- 项目上限在每次调用时读取 DB；governor 对每个项目缓存 semaphore（同进程内首次上限生效）。
- 分片按历史耗时而非用例数，降低长尾分片等待。

## 验收
1. 单测 4 条通过。
2. 真机项目 cap=1 串行、null 恢复并发。
3. 分片 strategy=duration_lpt 且批次 passed。
4. 全量单测 2211 passed；核心契约 15 passed。
