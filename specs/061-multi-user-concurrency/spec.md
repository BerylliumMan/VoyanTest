# Feature Specification: 多用户并发隔离

**Feature Branch**: `061-multi-user-concurrency`
**Created**: 2026-11-13
**Status**: Draft

## 背景

当前执行、录制、生成三条链路都带进程内单例/全局锁：

- 录制只有一个 shared-CDP manager，所有用户共用同一 Chrome/profile；
- 生成会话只按 `session_id` 存取，未校验归属；
- UI 执行按 `project_id` 加锁，同项目不同用户也会互相排队。

需要让多用户同时录制、生成、执行，并让同一项目的不同用户互不阻塞。

## User Stories

### US1 多用户同时录制（P0）
两个用户同时开始录制时，各自拥有独立浏览器与 cookie，页面/事件互不串扰；一人停止不影响另一人。

**验收**：并发 start 返回不同 session；两人的 `/events` 只包含各自页面的导航/点击；各自 stop 后对方仍 recording。

### US2 生成会话归属隔离（P0）
生成会话只能被创建者读取/预览/导入；跨用户访问返回 404；同时生成受每用户/全局并发上限保护，超限返回 429 而不是无限打模型。

**验收**：用户 B 用 A 的 session_id 调 status/preview/import 均 404；A、B 同时上传互不影响；超过上限提示明确。

### US3 同项目跨用户 UI 并发（P0）
同一项目下，用户 A 与用户 B 的 UI 批次可同时执行；同一用户的多个 UI 批次仍串行，避免同一浏览器并发操作。

**验收**：A、B 各提一个含 2 秒等待的 UI 批次，`started_at` 重叠；A 连提两个批次仍串行；浏览器实例/锁按 `(project_id, user_id)` 隔离。

### US4 执行归属与回收（P1）
批次/单用例记录触发用户；用户浏览器在用户停止后按空闲策略回收，服务关闭时统一关闭。

**验收**：报告保留 `triggered_by`；空闲超过 `browser_idle_timeout_sec` 的 owner 浏览器被回收；应用 shutdown 不遗留 Chrome。

## Functional Requirements

- FR-001 BrowserPool 的实例和锁键改为 `(project_id, owner_id)`；`owner_id` 缺省 0 兼容内部/系统调用。
- FR-002 批次/单用例执行接收当前用户 id 并透传到 BrowserPool；API 批次仍不受项目锁限制。
- FR-003 同一 `(project, owner)` 的 UI 执行串行；不同 owner 并行。
- FR-004 录制按用户维护独立 manager/Chrome；每用户同时最多 1 个录制会话（沿用），全局最多 `recording_max_users`。
- FR-005 录制 manager 启动仍放后台常驻任务，避免 anyio cancel scope 问题；停止录制不立即杀浏览器（可复用），应用 shutdown 统一 stop。
- FR-006 生成 `AnalysisSession` 记录 `user_id/project_id`；status/preview/import/cancel/delete 校验归属，非本人 404（admin 可读）。
- FR-007 生成上传并发上限：每用户 `gen_max_active_per_user`（默认 2），全局 `gen_max_active_global`（默认 8），超限 429。
- FR-008 生成 DB 回退查询按 `user_id` 过滤（admin 除外）。
- FR-009 不改变现有 API 路径与报告字段；仅新增 429 语义与可选配置。
- FR-010 归属校验失败不得泄露 session 是否存在（统一 404）。

## Non-Goals
- 不做跨进程/多副本任务队列（仍单 worker）。
- 不做租户级资源配额计费。
- 不做录制浏览器池预热。

## Success Criteria
- SC-001 两个用户并发录制，各自 events 无交叉；同 URL 也不串。
- SC-002 跨用户生成会话访问 100% 404；并发上限返回 429。
- SC-003 同项目两个用户 UI 批次执行时间重叠 ≥50%；同用户批次不重叠。
- SC-004 全量单测与核心契约通过；真机双用户验证通过。
