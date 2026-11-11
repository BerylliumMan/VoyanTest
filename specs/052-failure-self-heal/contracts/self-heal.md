# Contract: 失败自愈

## GET /api/reports/runs/{run_id}/self-heal

200:
```json
{"run_id": 1, "case_id": 767, "failure_kind": "locator",
 "can_auto_heal": true,
 "cleared_steps": [{"step_order": 2, "description": "点击登录"}],
 "suggestions": ["已清理过期定位器，重跑后重新学习"],
 "actions": ["rerun"]}
```
404 run 不存在/无权；200 但 `can_auto_heal=false` 时 suggestions 给出人工建议。

## POST /api/reports/runs/{run_id}/self-heal

200:
```json
{"run_id": 1, "cleared": 1, "retry_batch_id": 690, "message": "已清理 1 个定位器并重跑"}
```
- 409：`failure_kind != locator` 或没有可清理步骤。
- 404：run 不存在/无权。
- 400：父批次已结束但无法重跑（无失败用例）。

## 错误码

- 401 未登录；403 无权项目；404 run 不存在；409 无可自愈项。
