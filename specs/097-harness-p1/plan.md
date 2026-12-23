# 097 Harness P1 实现计划

## 技术上下文

- 复用 096 的 `harness_profiles` / `harness_sessions` / `agent_events` / `agent_approvals` / `agent_artifacts`、`core/agent_harness`（context/loop/tools/runner/approval/policy）与 `/harness` 工作台。
- 协作任务：新增 `harness_teams` / `harness_team_tasks` / `harness_team_events`；规划 → 子任务入队 → 并发调度（`max_parallel` 1–4）→ 审阅 → 汇总。子任务仍是标准 `harness_sessions`（`team_id`、`team_role`、`task_seq` 关联），复用执行/审批/事件/产物链路。
- 固化：从子任务/普通会话的 `tool_call`/`tool_result` 事件提取浏览器动作与快照断言 → 生成 `test_cases` + `test_steps`，`compiled_script_meta.harness_replay` 存回放规格；执行侧 `run_test_case` 优先检测并走 `core/agent_harness/replay.py`（Playwright，不调 LLM）。
- 知识库：`harness_knowledge`；完成会话/团队自动沉淀（按 source 幂等），`ContextBuilder` 注入相关项目知识，`knowledge_search` 工具主动检索。
- 报告：`app/services/harness_report.py` 统一会话/团队报告（HTML + ReportLab PDF，A4，内嵌截图），设置 `share_token` 后可免登录访问 `/api/harness/share/{token}` 与 `/pdf`。
- 前端：`frontend/src/pages/harness` 三个 Tab（测试任务/协作任务/知识库），`p1.tsx` 提供 `TeamPanel`、`KnowledgePanel`、`SessionP1Actions`；复用现有 Arco 组件与 CSS Modules。

## 数据模型（幂等 DDL 在 `app/bootstrap/ddl.py`）

- `harness_teams`：id(32)、project_id、created_by、title、goal、status、max_parallel、worker/reviewer_profile_id、reviewer_verdict、summary、report_path、share_token/share_created_at、error、时间戳。
- `harness_team_tasks`：id、team_id、seq、title、goal、profile_id、status、session_id、result_summary、error、时间戳；唯一 `(team_id, seq)`。
- `harness_team_events`：id、team_id、seq、type、payload JSON、summary、created_at。
- `harness_knowledge`：id、project_id、title、content、tags、source_session_id、source_team_id、created_by、enabled、use_count、时间戳；索引 `(project_id, enabled)`、`(source_session_id)`、`(source_team_id)`。
- `harness_sessions` 增列：`team_id`、`team_role`、`task_seq`、`solidified_case_id`、`share_token`、`share_created_at`。

## 阶段

- Phase 0 规格与勘察：确认 096 模型/路由/执行器/前端结构与回放接入点。
- Phase 1 数据与基础服务：模型字段、DDL、`harness_knowledge.py`、`harness_teams.py` 基础 CRUD。
- Phase 2 固化与回放：`harness_solidify.py`（动作/断言提取、ref 解析、幂等）、`replay.py`、`run_test_case` 接入。
- Phase 3 报告与分享：`harness_report.py`（HTML/PDF/分享/撤销）、`/api/harness/share/*`。
- Phase 4 团队调度：`core/agent_harness/team.py`（规划、并发队列、审阅、取消、恢复）、worker/启动恢复、路由 API。
- Phase 5 知识注入：`ContextBuilder` 知识块、`knowledge_search`、自动沉淀钩子。
- Phase 6 前端：`p1.tsx` + `index.tsx` 三 Tab + 样式 + 会话操作条；390px 响应式。
- Phase 7 真机验收与文档：团队 v1/v2、固化回放、PDF/分享、全量单测/契约、镜像部署、任务与报告。

## 验证

- 单测：`tests/unit/test_harness_p1.py`（团队队列、固化、回放、知识、报告/PDF、工具参数解析、finish 兜底、DDL）。
- 契约：`tests/contract/test_harness_p1_api.py`（权限/错误码/分享/知识/团队/固化）。
- 真机：团队 v2（3 子任务并行，verdict=approve，报告 8 页 PDF）；会话固化 case 806 回放 passed；分享页 HTML/PDF 200；390px 无横向溢出。
- 回归：`tests/unit` 全量、`tests/contract` 相关文件、`npm run build`。

## 风险与决策

- 模型 `finish` 漏传 summary / arguments 二次编码：`llm.py::parse_tool_arguments` 宽松解析 + `loop.py` 用最后助手正文兜底 + 审阅摘要补结论。
- 规划器让 worker 做复核/写文件：`PLAN_SYSTEM` 明确只拆执行任务，复核由审阅阶段统一做。
- PDF 依赖：ReportLab + pypdf（镜像内安装，不依赖 Chrome）；报告 HTML 内嵌 base64 截图保证分享页离线可读。
- 分享安全：token 32 位随机、公开页不含内部事件 token/审批详情、可撤销。
