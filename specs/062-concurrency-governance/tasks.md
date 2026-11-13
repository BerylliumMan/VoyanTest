# Tasks

## Phase 0（P0）连接池与会话
- [x] T001 配置项：db_pool_size/db_max_overflow/db_pool_timeout/max_active_batches/max_active_ui_batches
- [x] T002 database.py 使用配置创建 engine
- [x] T003 run_api_case_server 在 HTTP 前释放连接、之后重新获取
- [x] T004 编排器执行阶段不长期持有 batch_db（短 session）
- [x] T005 admission service + 批次入口 429
- [x] T006 单测：pool 配置、session 释放、准入 429
- [x] T007 真机 4 用户 × 4 批 16 run 压测

## Phase 1（P0）录制并发
- [x] T008 PlaywrightMCPManager.is_alive + 健康检查
- [x] T009 _get_recording_manager 死 manager 重建
- [x] T010 全局 recording_start_lock + 失败清理
- [x] T011 _resolve_cdp_ws 页面等待重试
- [x] T012 单测：死 manager、锁超时、attach 失败清理
- [x] T013 真机 2 用户同时 start

## Phase 2（P1）多进程基础
- [x] T014 worker_heartbeats 模型/DDL/服务
- [x] T015 run_batches/test_runs owner_worker_id
- [x] T016 恢复逻辑按 owner/lease 过滤
- [x] T017 execution_controls 表与 stop/pause 持久化
- [x] T018 BrowserPool advisory lock
- [x] T019 scheduler 选主
- [x] T020 2 worker 故障注入

## Phase 3（P1）任务队列
- [x] T021 jobs 表 + job_queue service
- [x] T022 batch-run 入队（queue_enabled；gen 仍进程内，见遗留）
- [x] T023 executor loop 消费 + 幂等
- [x] T024 单测/契约

## Phase 4（P2）容量与观测
- [x] T025 项目并发上限接入准入/UI worker
- [x] T026 /metrics Prometheus 文本
- [x] T027 最小节点池视图（worker 心跳 + 浏览器实例 + 队列）
- [x] T028 全量回归、镜像、压测、合并推送
