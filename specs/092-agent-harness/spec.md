# Feature Specification: Agent Harness P0

**Feature Branch**: `092-agent-harness`
**Created**: 2026-12-14
**Status**: Draft

## 用户故事

### US1 会话式 Agent（P0）
作为测试工程师，我可以创建一个 Agent 会话，只描述目标（例如“为 046 项目执行用例 799 并解释结果”），Agent 自主多轮调用工具完成任务；我可以随时查看每一步的 thought / 工具调用 / 结果。

**验收**
1. `POST /api/agent/sessions` 创建会话后返回 session id，状态 `queued/running`。
2. 会话事件流包含 `session_started → thought → tool_call → tool_result → ... → session_finished`。
3. `GET /api/agent/sessions/{id}` 返回状态、计划、预算使用、最近事件。
4. 浏览器工具可完成 goto/snapshot/click/fill/press/screenshot。

### US2 运行中协作（P0）
作为用户，我可以在 Agent 运行时插入新要求（steer）、暂停、恢复、停止。

**验收**
1. `POST /sessions/{id}/messages` 在运行中追加用户消息，下一步生效。
2. `pause` 在当前步骤结束后进入 `paused`；`resume` 继续；`stop` 结束并保留事件。
3. 状态变更均写入事件。

### US3 工具审批（P0）
作为管理员，我可以要求高风险工具（如执行批次、修改元素）必须人工批准。

**验收**
1. 工具策略命中 approval 时，会话进入 `waiting_approval`，产生 `approval_required` 事件。
2. 审批接口批准后工具继续执行；拒绝则 Agent 收到拒绝结果并自行决定下一步。
3. 审批跨 API/worker 进程生效（共享存储）。

### US4 持久化与 Trace（P0）
作为用户，我可以刷新页面/重启服务后继续查看会话；所有事件可回放。

**验收**
1. 事件按 `(session_id, seq)` 持久化，支持 `?after_seq=` 增量拉取。
2. 进程重启后，`running` 会话被标记 `interrupted`，可 `resume` 从最近检查点继续。
3. 每个工具调用有参数摘要/结果摘要/耗时/错误。

### US5 Agent Workspace（P0）
作为用户，我在一个页面完成：选项目/Profile、创建会话、对话、看时间线、审批、看产物、暂停/停止。

**验收**
1. 会话列表、消息输入、时间线、审批卡、状态控制可用。
2. 页面轮询事件增量，运行中可插话。
3. 可从用例/报告页跳转创建带上下文的会话（P0 先提供入口按钮）。

### US6 Profiles（P0）
系统内置两个 Profile：
- `ui-executor`：浏览器操作执行 UI 目标。
- `ui-healer`：读取失败运行、分析并尝试修复（元素/用例），需要审批写操作。

**验收**
1. 建会话时可选 Profile。
2. 不同 Profile 有不同系统提示与工具白名单。

## 功能需求

- FR-001 会话/消息/事件/审批/产物持久化到 PostgreSQL。
- FR-002 AgentLoop 使用 OpenAI 兼容 function calling；每步最多一个工具调用（P0）。
- FR-003 上下文包含 project 信息、profile prompt、最近事件摘要；超过阈值压缩为摘要事件。
- FR-004 ToolBus 至少包含：browser.goto/snapshot/click/fill/press/screenshot/wait、platform.list_cases/get_case/run_case/batch_status/get_run_report、platform.list_elements/heal_element、finish。
- FR-005 工具级策略：allow / approval / deny，按 tool 名与 profile 配置。
- FR-006 预算：max_turns、timeout_s、max_tool_calls；超限安全结束。
- FR-007 SSE 或增量轮询接口输出事件。
- FR-008 敏感字段（cookie/password/token）脱敏后写事件。
- FR-009 运行会话有 owner 与心跳；重启恢复将孤儿会话标记 interrupted。
- FR-010 前端 Workspace 替代独立 Harness 页面入口。

## 非目标（P0）

- 不做通用 shell/文件系统 Agent。
- 不做子 Agent、长期记忆/RAG、多模型路由、计费。
- 不替换现有确定性批次执行；Agent 通过工具调用它。

## 成功标准

- SC-001 真机完成 2 个 golden 场景：执行并解释一条 UI 用例；分析一条失败运行并给出/执行修复建议。
- SC-002 全程事件可回放，审批链路跨进程可用。
- SC-003 单测 + 契约测试覆盖会话、审批、工具策略、事件分页。
- SC-004 现有批次/报告/元素库功能不回归。
