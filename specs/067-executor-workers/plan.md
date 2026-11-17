# 067 Plan

- 配置：`queue_consumer_enabled=True`、`queue_job_max_attempts=3`、`queue_reclaim_interval_sec=20`。
- `app/services/job_queue.py`：`reclaim_stale(db)`（running + owner 心跳过期/不存在 → queued/failed）、`_worker_alive` 复用 worker_registry。
- `app/services/queue_worker.py`：仅当 consumer 开启时启动；循环内周期 reclaim；batch payload 增加 user_id/owner_id；完成 finally 调 notify_batch_completed。
- `app/worker.py`：argparse/日志/心跳/启动恢复/消费循环/SIGTERM 优雅退出；`python -m app.worker`。
- `app/main.py`：queue worker 启动条件改为 queue_enabled && queue_consumer_enabled；API 入队 payload 增加 user_id。
- 测试：`tests/unit/test_executor_queue.py`；契约不变；真机双 worker + kill 验证。
- 部署：docs/executor-workers.md；docker run 第二个容器执行 `python -m app.worker`。
