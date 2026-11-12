# Quickstart: 057

1. 建基线：`curl -X POST /api/visual/cases/767/baseline -d '{"run_id":1062}'`
2. 改页面→跑用例→`GET /api/visual/runs/{run_id}` 看 `visual_diff.diff_image_path`。
3. 看 diff 图：`GET /api/visual/runs/{run_id}/diff`。
4. 项目阈值：`PUT /api/visual/projects/47/threshold {"threshold":0.1}`。
5. 基线管理：`GET /api/visual/baselines?project_id=47`，`DELETE /api/visual/baselines/1`。
6. 录制断言：点击元素后 `POST /api/recordings/{sid}/assertions {"assertion_type":"visible","expected":"BASELINE-2026"}`，响应 selector 应为最近点击元素。
