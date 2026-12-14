# Tasks: Agent Harness P0 (092)

## Phase 0 数据层
- [x] T001 模型 `app/models/agent_harness.py`（Profile/Session/Message/Event/Approval/Artifact）+ 注册 models/__init__、db_models
- [x] T002 `app/services/agent_harness.py`：会话 CRUD、事件追加/分页、审批 CRUD、Profile 查询/种子
- [x] T003 `app/main.py` 幂等 DDL + Alembic `092_agent_harness.py`

## Phase 1 Kernel
- [x] T004 `core/agent_harness/config.py`：默认 Profile（ui-executor/ui-healer）与预算
- [x] T005 `core/agent_harness/llm.py`：ModelGateway（function calling、重试、usage）
- [x] T006 `core/agent_harness/policy.py`：allow/approval/deny 评估
- [x] T007 `core/agent_harness/tools.py`：ToolBus + browser.* / platform.* / finish 工具
- [x] T008 `core/agent_harness/context.py`：ContextBuilder（历史、摘要、压缩）
- [x] T009 `core/agent_harness/loop.py`：AgentLoop（turn、steering、pause/resume/stop、审批、checkpoint、预算）
- [x] T010 `core/agent_harness/runner.py`：会话执行入口（浏览器生命周期、事件落库、收尾）

## Phase 2 API
- [x] T011 `app/routers/agent_harness_router.py`：sessions/messages/events/approvals/profiles/pause/resume/stop
- [x] T012 main 注册路由 + 启动恢复 orphan 会话
- [x] T013 权限与项目过滤

## Phase 3 前端
- [x] T014 `frontend/src/pages/agent/index.tsx`（列表、创建、对话、时间线、审批、状态控制、产物）
- [x] T015 routes/locale/layout 菜单「AI 能力 → Agent Workspace」
- [x] T016 报告/用例页「交给 Agent」入口（`frontend/src/utils/agentHandoff.ts`；用例行「交给 Agent 执行」→ ui-executor；报告运行详情「交给 Agent 排查」→ ui-healer；工作台 `?session=` 深链 + 产物截图缩略图）

## Phase 4 验证
- [x] T017 单测：policy、context、loop（fake LLM/tools）、事件分页
- [x] T018 契约：sessions/events/approve
- [x] T019 真机：ui-executor 在 8898 演示站完成填值/点击/截图并 finish（7 轮）；ui-healer 读 run 1058 报告、审批通过写回元素 1、审批拒绝不写回；产物归档 `data/agent_harness/<sid>/` 且下载端点 200
- [x] T020 全量回归（单测 2355 passed；契约 092 三件套 passed，其余失败与 HEAD 基线一致）、镜像 voyantest:092-agent、部署 API+worker、合并 master、push local

## Phase 5 FR-004 补齐（2026-12-14）
- [x] T021 ToolBus 补齐 `platform_run_case`（建批次 source=agent_harness → `run_batch_test_cases` → 回读运行结果，超时返回 batch_id 供轮询）、`platform_batch_status`（批次状态+运行明细，`wait_s` 轮询）、`platform_heal_element`（等价 `platform_update_element`）
- [x] T022 ui-healer Profile 同步：allowlist 增加三个新工具；`approval_tools` = platform_update_element / platform_heal_element / platform_run_case（batch_status 只读放行）；提示词补充重跑验证步骤
- [x] T023 单测 5 条（FR-004 工具名覆盖、healer 策略、heal_element 别名派发、batch_status 缺失/轮询、run_case 缺参）→ `tests/unit/test_agent_harness.py` 13 passed；全量单测 2360 passed
- [x] T024 真机：容器内 ToolBus 直调（batch_status 批次 798、run_case 用例 760 → 批次 843 passed）；ui-healer 会话 `654ea91c…` 用 platform_batch_status 查批次 843 完成；会话 `fd86d6bc…` 触发 platform_run_case 审批（approval id=3）→ 批准 → 批次 844 passed（run 1297）
- [x] T025 部署修正：worker 容器 reports 卷绑定由误写的 `oyantest-reports`（空卷）改为 `voyantest-reports`
