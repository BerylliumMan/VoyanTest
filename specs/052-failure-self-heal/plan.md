# Plan: 失败自愈闭环

## 技术上下文

- 失败分类：`app/services/failure_triage.py`（049）。
- 批次收尾：`app/services/batch_finalize.py::finalize_batch`（汇总→重试→通知）。
- 报告步骤：`load_report_steps` / `classify_report`；run.report_path JSON。
- 学习定位器：`test_steps.learned_locator`、`test_steps.healed_selector`。
- 重跑：`app/services/batch_rerun.py::create_rerun_batch`。

## 结构

- 新增 `app/services/self_heal.py`：
  - `analyze_run(db, run) -> dict`
  - `clear_stale_locators(db, run) -> list[dict]`（返回清理的 step 摘要）
  - `maybe_self_heal(db, batch, summary) -> int | None`（自动，返回重试批次 id）
  - `trigger_self_heal(db, run, user) -> dict`（手动）
- 修改 `app/services/batch_finalize.py`：在 049 环境重试之后、通知之前调用 `maybe_self_heal`，结果并入 failure_summary。
- 修改 `app/routers/report_router.py`：新增 GET/POST `/api/reports/runs/{id}/self-heal`。
- 配置 `app/config.py`：`self_heal_enabled=True`、`self_heal_max_cases=20`。

## 阶段

1. 服务与配置；2. 批次接入；3. API；4. 单测/契约；5. 真机；6. 合并。
