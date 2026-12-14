# Implementation Plan: Agent Harness P0

**Branch**: `092-agent-harness`

## 技术上下文

- 后端：FastAPI + SQLAlchemy async + PostgreSQL（沿用 `AsyncSessionLocal`）
- LLM：`core.llm_wrapper._resolve_config` 解析 OpenAI 兼容配置；`AsyncOpenAI.chat.completions.create(tools=...)`
- 浏览器：`core.playwright_manager.PlaywrightMCPManager`（本地 Playwright MCP）
- 审批：`core.harness.approval`（文件共享存储）复用，key 使用 `session_id:seq`
- 事件：`agent_events` 表 + seq 增量；Trace 由事件组成
- 前端：React 18 + Arco，新增 `pages/agent/index.tsx`，轮询增量事件

## 模块结构

```text
app/models/agent_harness.py        AgentProfile/Session/Message/Event/Approval/Artifact
app/services/agent_harness.py      会话 CRUD、事件追加/分页、审批落库、启动/恢复
core/agent_harness/
  config.py      Profile 默认定义与预算
  llm.py         ModelGateway（function calling + 重试 + 成本估算）
  context.py     ContextBuilder（prompt + 事件历史 + 压缩）
  tools.py       ToolBus + browser/platform/test 工具适配器
  policy.py      工具策略评估
  loop.py        AgentLoop（step/turn、steering、pause/stop、checkpoint）
  runner.py      会话执行入口（后台任务、owner、浏览器生命周期）
app/routers/agent_harness_router.py
  POST /api/agent/sessions
  GET  /api/agent/sessions
  GET  /api/agent/sessions/{id}
  POST /api/agent/sessions/{id}/messages
  POST /api/agent/sessions/{id}/pause|resume|stop
  GET  /api/agent/sessions/{id}/events?after_seq=
  GET  /api/agent/sessions/{id}/approvals
  POST /api/agent/approvals/{id}/decision
  GET  /api/agent/profiles
alembic/versions/092_agent_harness.py
frontend/src/pages/agent/index.tsx + routes/locale
```

## Phase 0：数据与模型
- 6 张表 + 幂等 DDL + Alembic 迁移
- Profile 种子：ui-executor、ui-healer

## Phase 1：Kernel
- ModelGateway：`chat(messages, tools)` 返回 `{content, tool_calls, usage}`
- ToolBus：注册工具 schema、执行、结果摘要；browser/platform 工具
- Policy：profile 配置 allow/approval/deny
- Loop：状态机、事件、steering、审批、预算、checkpoint
- Runner：创建浏览器、执行循环、收尾、异常落事件

## Phase 2：API 与恢复
- 路由 + 权限（项目过滤）
- 后台任务启动；startup 恢复孤儿会话
- 审批接口跨进程

## Phase 3：前端 Workspace
- 会话列表/新建（项目、Profile、目标）
- 时间线（消息/thought/tool/approval/artifact）
- 输入框（运行中 steer）、暂停/继续/停止
- 审批卡、产物链接

## Phase 4：验证
- 单测：loop（fake LLM/tools）、policy、context 压缩、事件分页
- 契约：sessions/events/approve
- 真机：ui-executor 打开测试页点击并断言；ui-healer 分析失败运行
- 镜像 092、部署、回归、合并 push

## 风险

- 模型 function calling 兼容性 → 失败时降级 JSON 指令模式（P0 先做 function calling，真机验证）
- MCP manager 生命周期 → 每个会话独立 manager，finally 关闭
- 长会话 token → P0 只保留最近 N 条事件 + 摘要，后续增强
