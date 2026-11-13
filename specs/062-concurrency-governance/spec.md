# Feature Specification: 多用户并发治理（P0–P2）

**Feature Branch**: `062-concurrency-governance`
**Created**: 2026-11-13
**Status**: Draft
**Input**: 多用户并发调研结论：单机 4C/8G 在 16 个 API run 时连接池耗尽；2 个用户同时开始录制必失败；多 worker 状态不安全；缺项目级配额与可观测性。

## 背景

061 已实现录制按用户隔离、生成归属与同项目跨用户 UI 并发。压测暴露：
- `pool_size=5 + max_overflow=10 = 15`，8 个批次（每批 1 个编排 session）+ 8 个 API 用例 session = 16，连接池 30s 超时，报告接口被饿死。
- 2 个用户同时 `POST /api/recordings/start` 均 500；顺序启动正常。
- 执行控制、BrowserPool 锁、录制 manager、生成任务、Agent 连接、启动恢复/调度器均为进程内状态，`APP_WORKERS>1` 不安全。
- 无准入控制、无项目级并发配额、无连接池/队列/浏览器指标。

## 用户故事

### US1（P0）API 执行不再打爆连接池
作为测试负责人，我提交 4 个用户 × 4 个批次（16 条慢 API 用例）时，所有批次正常完成，报告接口保持可访问，不出现 `QueuePool limit`。

**验收**：16 条 2s API run 全部终态；无连接池超时日志；`GET /api/reports/batches/{id}` p95 < 500ms；不产生永久 running 批次。

### US2（P0）录制并发启动可用
作为两个同时开始录制的用户，我们都能拿到 recording 会话并看到至少 1 条 navigation 事件，互不串页；任一失败后下一次启动不复用死浏览器。

**验收**：2 个用户同时 POST start 均 200；`/current` 各自返回自己的 session；events ≥ 1；stop 后 manager 可被下次启动复用或重建。

### US3（P0）过载时快速拒绝
作为平台，当活跃批次/浏览器接近容量时，新批次返回 429 并带可读原因，而不是排队 30 秒后失败。

**验收**：超过 `max_active_batches` 或 `max_active_ui_batches` 返回 429；已有批次不受影响。

### US4（P1）多 worker 安全
作为运维，我可以把 `APP_WORKERS` 调到 2–4：stop 请求打到任意 worker 生效；重启只回收本 worker 名下/租约过期的任务；定时任务只由一个 leader 执行。

**验收**：2 worker 下停止任意批次 2s 内生效；kill 一个 worker 只回收其名下 run；scheduler 日志只出现一个 leader。

### US5（P1）任务队列与租约
作为平台，批次/生成任务进入 PostgreSQL 队列，由 executor 抢占执行；worker 崩溃后租约过期可重试，任务不丢。

### US6（P2）容量与可观测性
作为运维，我能看到连接池等待、活跃批次、活跃浏览器、每项目并发、队列长度；可为项目设置并发上限；浏览器节点可水平扩展。

## 功能需求

- FR-001：DB 连接池参数可通过环境变量配置，默认 `pool_size=20`、`max_overflow=20`、`pool_timeout=10`。
- FR-002：API 用例在 HTTP 等待期间不得持有数据库连接；批次编排 session 不得跨整个批次长期持有（至少执行阶段释放）。
- FR-003：录制启动按用户串行化 + 全局启动互斥；manager 必须做进程/端口健康检查；attach 失败必须停止并移除 manager。
- FR-004：录制 attach 等待页面 target 最多 15s，失败返回 503/500 明确原因，不缓存死 manager。
- FR-005：批次提交前做准入检查；超限 429，返回 `max_active_batches`/`max_active_ui_batches`。
- FR-006：新增 `worker_heartbeats` 表；worker 每 10s 心跳；恢复只处理租约过期任务。
- FR-007：run_batches/test_runs 增加 `owner_worker_id`；创建/抢占时写入。
- FR-008：`execution_controls` 表持久化 stop/pause/resume；跨 worker 查询。
- FR-009：BrowserPool 项目锁增加 PostgreSQL advisory lock（`pg_try_advisory_lock(hashtext(...))`），本地锁保留为快速路径。
- FR-010：scheduler 与空闲回收使用 advisory lock 选主。
- FR-011：新增 PostgreSQL 任务队列（`jobs` 表）与 `FOR UPDATE SKIP LOCKED` 抢占；批次/生成可入队。
- FR-012：Agent 注册表记录 `agent_id → worker_id, last_seen`；跨 worker 查询在线状态；分片要求同 worker。
- FR-013：项目级并发配额：`projects.max_concurrency` 为硬上限，准入和 governor 都读取。
- FR-014：指标：`/metrics` 暴露连接池等待、活跃批次、活跃浏览器、队列长度、活跃录制数。
- FR-015：浏览器节点池：执行器可按节点标签选择浏览器节点，节点不可用自动降级本机。
- FR-016：不改变现有 API 路径与字段语义；新增字段可空、默认行为兼容。
- FR-017：所有新增表/列走 Alembic 与启动幂等 DDL 双轨。
- FR-018：P0 完成后 4C/8G 单机需通过 4 用户 × 4 批（16 run）压测；P1 完成后通过 2 worker 故障注入。

## 非目标

- 不做 Kubernetes/云原生自动扩缩容。
- 不做跨地域多活。
- 不重写前端页面。
- 不在本期实现完整的浏览器节点调度器（P2 只做最小节点选择与降级）。

## 成功标准

- SC-001：4 用户 × 4 批 16 run，0 次 `QueuePool` 超时，报告 p95 < 500ms。
- SC-002：2 用户同时录制 start 均 200，events ≥ 1。
- SC-003：过载请求 429 比例 100%，无 30s 超时。
- SC-004：2 worker 下 stop 生效 < 2s，kill worker 不误杀其他任务。
- SC-005：全量单测 ≥ 2216 通过，核心契约 ≥ 31 通过。
