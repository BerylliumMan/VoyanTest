# Feature Specification: P0 可靠性（录制 CDP、崩溃恢复、CI 契约门禁）

**Feature Branch**: `056-reliability`
**Created**: 2026-11-12
**Status**: Draft
**Input**: 用户「先做P0P1，走spec」；P0 三项：录制 CDP 可用、批次/运行崩溃恢复、CI 契约测试门禁。

## 背景

- 录制启动调用 `browser_cdp_session`，但 `@playwright/mcp` 0.0.84 无此工具，录制必然失败。
- `PlaywrightMCPManager` 已有 `shared_cdp=True` 能力：自己拉起带 `--remote-debugging-port=0` 的 Chromium，MCP 用 `--cdp-endpoint` 附着，并暴露 `cdp_url`（HTTP）。
- 服务重启后，`run_batches` 可能停留 `running`、`test_runs` 停留 `pending/running`，报告永久“执行中”。
- CI 只跑单测和一个 Web UI E2E，049–055 的契约测试未进入门禁。

## User Scenarios & Testing

### User Story 1 - 服务端录制可启动并捕获事件 (Priority: P1)

用户在有活动浏览器或没有活动浏览器的情况下，输入目标 URL 开始录制；系统用 shared-CDP Chromium 建立 CDP 连接，导航后事件流中出现 navigate 事件。

**Why this priority**: 录制是生成用例的入口，当前 100% 失败。

**Independent Test**: 调用 `POST /api/recordings/start` 后 `GET /events`，事件数 > 0 且包含目标 URL。

**Acceptance Scenarios**:

1. **Given** 无 shared-CDP 浏览器，**When** 开始录制，**Then** 系统创建 shared-CDP Chromium，返回 200 且 status=recording。
2. **Given** 录制已启动，**When** 导航到目标 URL 完成加载，**Then** `/events` 出现 navigate 事件，url 为目标 URL。
3. **Given** 浏览器不可用，**When** 开始录制，**Then** 返回 503/500 且错误信息说明 CDP 不可用，不留下脏会话。

### User Story 2 - 重启后不留下假运行批次 (Priority: P1)

服务重启后，所有未结束的批次与运行被收敛为 failed，报告可正常结束；测试计划轮次同步回填。

**Why this priority**: 假 running 会阻塞同计划轮次启动，并让用户误以为仍在执行。

**Independent Test**: 在 DB 造 running 批次 + pending/running run，调用恢复函数（或重启服务），断言全部 failed 且 finished_at 非空。

**Acceptance Scenarios**:

1. **Given** 批次 running、run pending/running，**When** 启动恢复执行，**Then** 批次 failed、runs failed、finished_at 写入、failure_reason 说明服务重启。
2. **Given** 批次来自 test_cycle，**When** 恢复执行，**Then** 对应轮次不再是 running，计划项回填 failed。
3. **Given** 没有孤儿记录，**When** 恢复执行，**Then** 无写入、无异常。
4. **Given** 恢复过程中单条记录异常，**When** 启动继续，**Then** 记录日志且不阻塞服务启动。

### User Story 3 - CI 契约门禁 (Priority: P2)

PR 到 master 时，CI 在单测之后运行全部 `tests/contract`，失败则阻断。

**Independent Test**: 检查 `.github/workflows/ci.yml` 存在 contract 步骤，CI 日志显示通过/失败。

**Acceptance Scenarios**:

1. **Given** PR，**When** CI 运行，**Then** unit → contract → e2e 顺序执行。
2. **Given** 某个契约失败，**When** CI 运行，**Then** job 失败，不进入 e2e。

### Edge Cases

- `/json/list` 暂无 page 时，需要创建 about:blank 页面再取 ws URL。
- `cdp_url` 是 HTTP 端点而非 ws；不能把 HTTP 地址直接交给 websockets。
- 录制浏览器是 headless；事件来自 CDP，不依赖前端画面。
- 多 worker 部署下恢复可能误杀其他实例的批次；当前固定 `APP_WORKERS=1`，在文档中声明限制。
- 数据库未初始化时恢复函数直接返回。

## Requirements

### Functional Requirements

- **FR-001**: 录制启动 MUST 优先使用 `manager.cdp_url`（HTTP）解析页面级 `webSocketDebuggerUrl` 并连接，不得依赖不存在的 `browser_cdp_session` 工具。
- **FR-002**: 解析 CDP 页面 MUST 优先 `/json/list` 的 page target；无 page 时 MUST 通过 `/json/new?url=about:blank` 创建后重试；超时 5s。
- **FR-003**: 录制启动 MUST 确保使用 `shared_cdp=True` 的 `PlaywrightMCPManager`；池中无可用实例时创建并注册到 project 0。
- **FR-004**: 服务启动 MUST 将 `run_batches.status='running' AND finished_at IS NULL` 收敛为 failed，写入 finished_at，并按 runs 统计回填 passed/failed。
- **FR-005**: 服务启动 MUST 将 `test_runs.status IN ('pending','running') AND end_time IS NULL` 收敛为 failed，failure_kind='unknown'、failure_reason='服务重启，执行被中断'、end_time=now。
- **FR-006**: 恢复 MUST 对 `source='test_cycle'` 的批次调用 `sync_cycle_from_batch`，使轮次/计划项收敛；单条失败只记日志。
- **FR-007**: 恢复 MUST 幂等：无孤儿时不产生写入。
- **FR-008**: CI MUST 在单测后运行核心特性契约集（049–055 共 7 个文件），失败阻断；E2E 仍保留。
- **FR-009**: 录制失败 MUST 返回可诊断错误（区分“无浏览器”“无 CDP 端点”“解析页面失败”）。

### Key Entities

- **RunBatch**：批次状态 running/passed/partial/failed/cancelled、finished_at、passed/failed 计数。
- **TestRun**：运行状态 pending/running/passed/failed/skipped/cancelled、failure_kind、failure_reason、end_time。
- **RecordingSession**：内存会话 + DB 历史；start 后 cdp_session_ref 必须具备 CDP 连接。

## Success Criteria

- **SC-001**: 服务端录制启动成功率 100%（3 次连续启动/停止），事件数 > 0。
- **SC-002**: 重启后 `SELECT count(*) FROM run_batches WHERE status='running'` = 0，`test_runs` pending/running = 0。
- **SC-003**: 恢复函数单测覆盖 3 种状态组合，全部通过。
- **SC-004**: CI 的 contract 步骤在 PR 上可见，且本地 29+ 契约全通过。

## Assumptions

- 单实例部署（APP_WORKERS=1）；多实例心跳/租约不在本期。
- 录制浏览器由服务端拉起，用户通过事件流而非实时画面确认操作。
- 崩溃恢复不重建报告、不发送完成通知。
