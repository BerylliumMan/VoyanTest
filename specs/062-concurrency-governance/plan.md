# Implementation Plan: 多用户并发治理

## 技术上下文
- FastAPI + SQLAlchemy async + PostgreSQL 15；`APP_WORKERS` 由 uvicorn 控制。
- 现有：`app/execution_control.py`、`core/browser_pool.py`、`app/routers/recordings/__init__.py`、`app/routers/gen/state.py`、`agent/manager.py`、`app/scheduler.py`。
- 新表：`worker_heartbeats`、`execution_controls`、`jobs`；新增列：`run_batches.owner_worker_id`、`test_runs.owner_worker_id`。
- 迁移：`alembic/versions/062_*.py` + `app/main.py` 幂等 DDL。

## 阶段
### Phase 0（P0）连接池与 session 生命周期
1. `app/config.py` 增加 `db_pool_size/db_max_overflow/db_pool_timeout/max_active_batches/max_active_ui_batches`。
2. `app/database.py` 使用配置创建 engine；pool 默认 20+20。
3. `run_api_case_server` 在 `run_api_case` 前 `await db.close()`，执行后重新取连接；确保环境写回/落库正常。
4. 编排器在执行阶段释放 `batch_db`（改为短 session helper 或提前 close），避免整批持有。
5. `app/services/admission.py`：统计 running/running+pending 批次数与 UI 批次数；批次提交入口调用，超限 429。
6. 单测 + 压测 16 run。

### Phase 1（P0）录制并发
1. `PlaywrightMCPManager.is_alive()`：Chrome 进程存活 + cdp_url。
2. `_get_recording_manager` 健康检查；死 manager 停止并移除。
3. `_recording_start_lock`（全局）包住 manager 获取、navigate、attach；失败停止并移除。
4. `_resolve_cdp_ws` 轮询页面 target 最多 15s；支持重试。
5. 单测 + 2 用户同时 start 真机。

### Phase 2（P1）多进程基础
1. `worker_heartbeats` 模型/服务；启动注册、10s 心跳、退出清理。
2. `owner_worker_id` 列；批次/运行创建写入；恢复仅处理 owner 心跳过期或 owner 为空且租约过期的记录。
3. `execution_controls` 表；stop/pause/resume 写 DB；执行循环异步查询（低频）。
4. BrowserPool advisory lock；scheduler/空闲回收 leader 选举。
5. 2 worker 故障注入。

### Phase 3（P1）任务队列
1. `jobs` 表（kind/payload/status/owner/lease/attempts）。
2. `app/services/job_queue.py`：enqueue/claim/heartbeat/complete/fail/reap。
3. batch-run 与生成入口入队（可配置 `queue_enabled`，默认 false 兼容单进程）。
4. executor loop 消费；幂等。

### Phase 4（P2）容量与观测
1. `projects.max_concurrency` 已存在，接入准入与 UI worker。
2. `/metrics` Prometheus 文本：pool wait、active batches、browsers、recording、jobs。
3. 浏览器节点池最小实现：`browser_nodes` 配置 + 节点健康 + 降级。
4. 压测与验收。

## 风险
- session 提前 close 可能影响事务语义：只读后关闭，写操作重新开 session。
- advisory lock 与 async engine 连接占用：锁连接需独立短连接，避免占池。
- 队列启用后 API 语义变化：默认关闭，灰度开启。
- 录制全局启动锁会拉长启动排队时间，但可避免并发 500；先保证正确性。
