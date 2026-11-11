# Data Model: 失败自愈闭环

不新增表/列；复用：

- `run_batches.failure_summary JSON`：新增 `self_heal` 键
  ```json
  {"locators_cleared": 2, "retry_batch_id": 690,
   "candidates": [{"case_id": 767, "step_order": 2, "learned": "..."}]}
  ```
- `run_batches.parent_batch_id`：自愈批次指向父批次，用于防链式。
- `run_batches.auto_retry`：自愈批次为 true。
- `test_steps.learned_locator` / `healed_selector`：清理目标。
- `test_runs.failure_kind`：必须为 `locator`。
