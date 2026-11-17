# 067 真实多进程 Executor

## 用户故事
- US1：作为运维，我可以单独启动 N 个 executor 进程消费任务队列，API 进程不执行长任务。
- US2：作为用户，executor 崩溃后我的批次不会永久 running，任务会被回收/标记失败。
- US3：作为发起人，排队执行的批次完成后我仍能收到完成通知。
- US4：作为开发，我能用 1 API + 2 executor 实跑并看到任务归属到具体 worker。

## 功能需求
- FR-001 配置 `queue_consumer_enabled`：API 可只入队不消费；默认 True 保持旧行为。
- FR-002 新增 `python -m app.worker` 独立执行进程：心跳、恢复、队列消费、优雅退出，无 HTTP。
- FR-003 API 批量执行路径在 `queue_enabled` 下统一入队（保持数据集/初始化/stop_on_error 等特殊路径内联）。
- FR-004 入队任务携带 `user_id`/`owner_id`，worker 执行时传 owner（浏览器池隔离）并在完成/失败后通知发起人。
- FR-005 任务租约：worker 心跳过期或 process 不存在时，running 任务回收为 queued（attempts<max），超限 failed。
- FR-006 未知任务类型标记 failed，不阻塞队列。
- FR-007 executor 进程启动时注册心跳，退出时心跳标 stopping/dead。
- FR-008 部署文档：API 容器 + worker 容器命令与环境变量。

## 验收
- SC-001 1 API + 2 workers：连续提交 6 批，全部 passed，`owner_worker_id` 落在 worker 心跳 ID 上。
- SC-002 kill 执行中的 worker：任务在租约期后重新入队并由另一 worker 完成，或标记 failed（attempts 超限）。
- SC-003 排队批次完成通知存在。
- SC-004 全量单测/核心契约通过。
