# 混合批次契约

`POST /api/testcases/batch-run` 请求体不变；当 `case_ids` 同时含 `case_kind=api` 与 UI 用例、
`concurrency>1` 时：

1. 先并发执行 API 子集（`test_runs.worker_label=server:0`）。
2. 再执行 UI 子集（原有路径）。
3. 响应仍为 `{batch_id,total,started,status}`；结果在 `/api/reports/batches/{id}` 查看。
