# Feature Specification: 并行执行与自动分片

**Feature Branch**: `051-parallel-execution`
**Created**: 2026-11-11
**Status**: Draft
**Input**: User description: "P0-P2 都做：先做并行执行（API 并发、UI 多 worker、多客户端分片）。"

## 背景

执行内核目前是**严格串行**的：

- `core/runner/_orchestrator.py:774` 的文档写明 "Execute multiple test cases sequentially in a single browser"；
- `core/runner/_orchestrator.py:925` 整个批次持有 `BrowserPool.project_lock(project_id)`，`:1083` 逐条 `for` 循环；
- 纯 API 用例也被同一把项目锁包住，API 之间也无法并行；
- 客户端侧 `agent/manager.py:81` 每个客户端一个执行锁；`docs/客户端部署与运行.md:222` 明确「单客户端同一时刻只执行一个用例，需要并行请部署多个客户端」，而平台目前**按批次只选一个客户端**，不会自动分片。

结果：大批次耗时随用例数线性增长；想并行只能人工拆批次、手工分配到多台客户端。本特性把「批次内并发」和「跨客户端分片」做成引擎能力，同时保持失败分类（049）、停止/暂停、报告口径不变。

**非目标**：跨项目资源调度/配额计费；服务端多进程（Celery/K8s）；把 UI 拆成多浏览器并行（本特性只提供可配置 worker 池，默认仍为 1，见 US4）。

## User Scenarios & Testing *(mandatory)*

### User Story 1 - API 批次并发执行 (Priority: P1)

纯 API 批次（含混合批次中 case_kind=api 的用例）不再一条一条跑，而是按可配置并发度执行；默认并发 4，可在批次参数里覆盖（1–32）。结果顺序、统计口径、失败分类与串行时一致。

**Why this priority**: API 用例没有浏览器/会话隔离问题，是风险最低、收益最直接的并发点；当前纯 API 批次也被项目锁串行化，属于明显浪费。

**Independent Test**: 用一个延迟 300ms 的 Mock 接口建 8 条 API 用例，并发 4 执行，总耗时明显低于串行（约 2 轮），批次 passed=8、报告顺序与用例顺序一致。

**Acceptance Scenarios**:

1. **Given** 8 条 API 用例、并发度 4，**When** 执行批次，**Then** 同一时刻最多 4 条在跑，全部完成后 passed=8，报告按提交顺序展示。
2. **Given** 批次并发度未指定，**When** 执行，**Then** 使用服务端默认值（4），并在批次详情展示实际并发度。
3. **Given** 并发度非法（0/负数/大于 32），**When** 提交批次，**Then** 返回 422 可读错误，不创建批次。
4. **Given** 并发执行中某条用例失败，**When** 其他用例继续，**Then** 失败被正常落库并分类（049），不影响其他用例。
5. **Given** 批次中有 UI 用例，**When** 执行，**Then** UI 用例仍走浏览器串行路径；API 用例的并发不破坏 UI 步骤顺序。

### User Story 2 - 执行锁解耦 (Priority: P1)

纯 API 批次不再持有项目浏览器锁，因此同一项目可以「API 批次跑着的同时 UI 批次照常跑」；UI 批次之间仍按项目串行，避免浏览器/MCP 争用。

**Why this priority**: 仅拆锁这一项就能让 API 回归与 UI 回归互不阻塞，改动小、可单独回归。

**Independent Test**: 启动一个耗时 5s 的 UI 批次，同时提交纯 API 批次；API 批次在 UI 批次结束前完成，且两者都 passed。

**Acceptance Scenarios**:

1. **Given** 项目正在跑 UI 批次，**When** 提交纯 API 批次，**Then** API 批次立即开始，不等待项目锁。
2. **Given** 项目正在跑 API 批次，**When** 提交 UI 批次，**Then** UI 批次获取浏览器锁并执行，两者互不破坏数据。
3. **Given** 两个 UI 批次同项目，**When** 同时提交，**Then** 第二个等待第一个结束（行为与现状一致）。

### User Story 3 - 多客户端自动分片 (Priority: P2)

批次可指定「自动分片到多个在线客户端」：平台按用例数把任务切成 N 个分片，轮询分配给选中的客户端并行执行；每个客户端内部仍串行；平台聚合为一个批次和一份报告，并支持按分片查看执行机器。

**Why this priority**: 客户端是最现实的横向扩容手段；当前只能人工拆批次，分片后 3 台客户端≈3 倍吞吐。

**Independent Test**: 2 个在线客户端、10 条 UI 用例、分片数 2，提交后两个客户端各跑 5 条，批次最终 passed=10，报告可见 shard=0/1 与客户端名。

**Acceptance Scenarios**:

1. **Given** 2 个在线客户端，**When** 提交 10 条用例并开启自动分片，**Then** 创建 2 个分片、轮询分配，两个客户端并行执行，批次汇总通过数。
2. **Given** 分片执行中某客户端掉线，**When** 平台检测到，**Then** 该分片标记 failed 并记录原因，其他分片继续，批次最终 partial/failed 可读。
3. **Given** 只有一个在线客户端，**When** 开启分片，**Then** 退化为单分片并正常执行，不报错。
4. **Given** 分片执行中用户停止，**When** 点击停止，**Then** 所有分片都被停止，未开始的分片标记 cancelled。

### User Story 4 - 服务端 UI worker 池（可配置，默认 1） (Priority: P2)

服务端执行 UI 批次时可配置 `ui_workers`（默认 1）：每个 worker 拥有独立的浏览器上下文/锁，按 worker 粒度并行；默认保持现状，避免资源与登录态互相污染。

**Why this priority**: 没有多客户端时，这是唯一能在单机提升 UI 吞吐的手段；但会话隔离/资源风险高，放在 P2 并默认关闭。

**Independent Test**: 设 `ui_workers=2`、4 条相互独立的 UI 用例，两条流水并行执行，总耗时约为串行一半；设回 1 时恢复串行。

**Acceptance Scenarios**:

1. **Given** ui_workers=1，**When** 执行 UI 批次，**Then** 与现状完全一致（串行、复用浏览器）。
2. **Given** ui_workers=2，**When** 执行 4 条 UI 用例，**Then** 两条 worker 流水并行，每条流水内部串行，批次统计正确。
3. **Given** ui_workers=2 且用例依赖同一登录态，**When** 执行，**Then** 文档明确提示需用 init 用例/独立账号；引擎不保证跨 worker 的 cookie 共享。

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: 纯 API 批次 MUST 支持批次内并发，并发度默认 4、可配置 1–32，并在批次详情可见。
- **FR-002**: 并发执行的结果 MUST 按提交顺序聚合，统计与串行一致；单条失败 MUST 不影响其他用例。
- **FR-003**: 纯 API 批次 MUST NOT 获取项目浏览器锁；UI 批次 MUST 继续按项目串行。
- **FR-004**: 停止/暂停 MUST 在并发模式下生效：停止后不再启动新用例，运行中的用例收到取消。
- **FR-005**: 批次 MUST 记录实际并发度（`run_batches.parallelism`）与 worker/分片标识（`test_runs.worker_label`）。
- **FR-006**: 客户端分片 MUST 支持按在线客户端轮询分配，聚合为同一批次；分片数默认 = 可用客户端数，可覆盖。
- **FR-007**: 分片失败（掉线/超时）MUST 记录原因并允许其他分片完成，批次最终状态可解释。
- **FR-008**: `ui_workers` MUST 可配置且默认 1；>1 时每个 worker 使用独立的浏览器实例与项目锁槽位。
- **FR-009**: 所有新增行为 MUST 向后兼容：未传新参数时行为与 050 一致。
- **FR-010**: 服务端配置项 MUST 支持环境变量与运行时设置，非法值回落默认并告警。

### Key Entities

- **RunBatch**：新增 `parallelism`（实际并发度，可空）；分片模式下 `shard_count`/`shard_plan` 记录分片计划。
- **TestRun**：新增 `worker_label`（如 `server:0` / `agent:<name>`）与 `shard_index`，用于报告展示。
- **ExecutionShard**：不建表；分片是批次内的一组用例，落库到 `test_runs.shard_index`。

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: 8 条 API 用例（单条约 300ms）并发 4 执行，墙钟时间 ≤ 串行的 60%。
- **SC-002**: 纯 API 批次不再阻塞同项目 UI 批次（实测 API 批次在 UI 批次结束前完成）。
- **SC-003**: 2 个客户端分片执行 10 条 UI 用例，总耗时 ≤ 单客户端的 65%（同环境实测）。
- **SC-004**: 并发/分片后，049 失败分类与批次统计与串行结果一致（同一用例集回归）。
- **SC-005**: `ui_workers=1` 时，050 全量契约与既有 UI 回归零差异。
