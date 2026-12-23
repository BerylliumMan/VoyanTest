# 097 Harness P1 — 协作、固化与知识闭环

## 目标

在 096 单任务 Harness 工作台基础上补齐 P1：

1. **多 Agent 协作 + 任务队列**：一个目标由规划 Agent 拆成多个可执行子任务，队列按并发上限调度，Worker 并行执行，审阅 Agent 汇总验收结论。
2. **会话固化 + 知识库**：已完成的浏览器会话可一键固化为项目内可重放用例（无需 LLM 即可回放）；完成会话的结论自动沉淀为项目知识，后续任务自动注入并可由 Agent 检索。
3. **报告 PDF / 分享 / 移动端**：会话报告可导出 PDF、生成只读分享链接（无需登录）；分享页与工作台适配窄屏。

## 用户故事

- **US1（P1）**：我在工作台输入一个测试目标，选择「协作任务」，系统拆分为若干子任务并在任务队列中展示（排队/执行/完成/失败），最多 N 个并行；全部结束后给出审阅结论和合并报告。
- **US2（P1）**：浏览器任务成功后，我点击「固化为用例」，在用例资产中得到一条可重复执行的用例；再次运行时不调用 LLM，按记录的步骤与断言回放，报告有逐步结果与截图。
- **US3（P1）**：会话完成后，结论自动进入知识库；我可以在工作台查看/搜索/新增/删除知识；新任务上下文自动带上相关项目知识，Agent 也可以用 `knowledge_search` 主动检索。
- **US4（P1）**：我可以把任务报告下载为 PDF，或生成/撤销只读分享链接；分享页在手机上可直接查看报告与截图。

## 功能需求

- FR-001 `POST /api/harness/teams` 创建协作任务：LLM 规划 2–4 个子任务（失败降级为单任务），子任务为独立 `harness_sessions`，状态 `queued/running/completed/failed/cancelled`，并发由 `max_parallel`（1–4，默认 2）控制。
- FR-002 协作任务状态：`planning/queued/running/reviewing/completed/failed/cancelled`；审阅 Agent 输出 `verdict=approved|changes_requested` 与结论；任务详情返回子任务、会话状态、事件与合并报告。
- FR-003 取消协作任务：取消排队/运行中子任务并拒绝其待审批；已完成的保留结果。
- FR-004 `POST /api/harness/sessions/{id}/solidify` 从会话事件提取浏览器动作（`browser_goto/click/fill/press/wait` 与快照断言），解析 ref → role/name 或 CSS/text 定位，生成 `test_cases`（`case_kind=functional`）+ `test_steps`，`compiled_script_meta.harness_replay` 保存回放规格；重复固化幂等（已固化返回原用例）。
- FR-005 回放：批次执行 UI 用例时若检测到 `harness_replay`，走确定性回放（Playwright，不调用 LLM），逐步记录日志/截图并写入 `test_runs`，参与批次统计与失败分类；回放失败给出明确步骤与原因。
- FR-006 知识库：`harness_knowledge` 表；`GET/POST/DELETE /api/harness/knowledge`；会话 `completed` 且非子任务自动沉淀一条（按 `source_session_id` 幂等）；`ContextBuilder` 注入项目相关知识与 `knowledge_search` 工具；Agent 可用工具查询。
- FR-007 报告 PDF：`GET /api/harness/sessions/{id}/report` 返回只读 HTML，`?format=pdf` 使用 ReportLab 合成 A4 PDF（8 页左右）；团队报告 `GET /api/harness/teams/{id}/report` 同样支持 HTML/PDF。
- FR-008 分享：`POST /api/harness/sessions/{id}/share` 与 `/teams/{id}/share` 生成随机 token（历史 token 保留，可撤销）；`GET /api/harness/share/{token}` 返回只读 HTML（免登录、移动端响应式），`/pdf` 返回 PDF；撤销后 404。
- FR-009 窄屏适配：分享页在 390px 宽可读；工作台侧栏在窄屏折叠为顶部条/抽屉，任务详情单列。
- FR-010 权限：团队/知识/固化/分享沿用项目权限（admin 或项目成员/创建者）；分享 token 只读且不可枚举。

## 非目标

- 不做跨机器分布式队列（协作任务在当前 worker 进程内并发调度，子任务仍写 DB 可恢复）。
- 不做实时协同编辑 / WebSocket 推送（沿用轮询）。
- 不做完整移动端 App；仅工作台与分享页响应式可用。
- 不替换现有单个任务模式；不改变 096 已有接口行为（新增字段可空）。

## 验收

- SC-001 真实模型下创建 2–4 任务协作任务，并发上限内的子会话并行运行，完成后审阅 verdict 落库、合并报告可读。
- SC-002 真实浏览器会话固化为用例后，再次以批次执行该用例 `passed`，运行日志含逐步回放且不消耗 LLM 轮次；篡改步骤/定位后能明确失败。
- SC-003 完成会话自动产出知识；新会话 system prompt 包含相关项目知识；`knowledge_search` 可检索到。
- SC-004 报告 PDF 下载 200 且为合法 PDF（%PDF 头）；分享链接未登录 200、撤销后 404；390px 视口分享页无横向溢出。
- SC-005 单元测试全绿；新增单测覆盖团队队列并发/取消、固化解析、知识、分享/PDF 降级；契约测试覆盖新端点权限与错误码。


## 实现落点（097）

- 后端：`app/models/agent_harness.py` + `app/bootstrap/ddl.py`（团队/子任务/团队事件/知识 + 会话固化/分享字段）；`app/services/harness_teams.py`、`harness_knowledge.py`、`harness_solidify.py`、`harness_report.py`；`core/agent_harness/team.py`、`replay.py`、`llm.py::parse_tool_arguments`；`app/routers/agent_harness_router.py`；`app/worker.py` 启动团队调度；`core/runner/_orchestrator.py` 回放接入；`requirements.txt` 增加 `reportlab`/`pypdf`。
- 前端：`frontend/src/pages/harness/p1.tsx`（`TeamPanel`/`KnowledgePanel`/`SessionP1Actions`）、`index.tsx` 三 Tab、`index.module.less` 样式。
- 设计决策：PDF 用 ReportLab 而非 headless Chrome（避免依赖 Chromium/打印服务，镜像可离线生成）；回放不调用 LLM，`harness_replay` 存于 `compiled_script_meta`；分享 token 存于会话/团队行，公开页不返回任何内部事件 token。
