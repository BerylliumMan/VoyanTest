# Quickstart

1. 两个用户各自 `POST /api/recordings/start`，检查 `/events` 不串。
2. 两个用户同时 `POST /api/testcases/batch-run`（同项目、UI 用例），比较 `started_at`。
3. 用户 B 访问用户 A 的 `GET /api/gen/status/{id}`，应 404。
4. 同一用户并发上传 3 个生成任务，应 429（默认上限 2）。
