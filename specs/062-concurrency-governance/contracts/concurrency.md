# Contracts

## POST /api/testcases/batch-run
新增可选字段：`queue`（bool，默认 false）。超限：
- 429 `{"detail":"活跃批次已达上限（20），请稍后重试"}`
- 429 `{"detail":"活跃 UI 批次已达上限（6），请稍后重试"}`

## GET /api/reports/batches/{id}
新增 `owner_worker_id`（可空）；不改变既有字段。

## POST /api/reports/batches/{id}/stop
任意 worker 可处理；写 `execution_controls.state=stopped`；2s 内生效。

## POST /api/recordings/start
- 200：正常；启动阶段全局串行，最多等待 `recording_start_timeout`。
- 503：`{"detail":"录制启动繁忙，请稍后重试"}`（全局锁等待超时）。
- 500：attach 失败，返回明确原因，不缓存 manager。

## GET /metrics
text/plain；指标：
- `voyantest_db_pool_checkedout`
- `voyantest_db_pool_size`
- `voyantest_active_batches`
- `voyantest_active_ui_batches`
- `voyantest_active_browsers`
- `voyantest_active_recordings`
- `voyantest_jobs_queued`

## 配置 API（P2）
`PUT /api/visual/projects/{project_id}/threshold` 已存在；项目并发上限复用 `PATCH /api/projects/{id}` 的 `max_concurrency`。
