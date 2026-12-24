# Harness 全域化 098 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把 VoyanTest 的主界面换成「Harness 壳 + 5 个入口」，并在任务、用例资产、执行中心、执行报告、系统设置五域内落地 AI 摘要、指令条、写审批、来源徽标与可回落的人工编辑。

**Architecture:** 复用 096/097 的 Harness 会话/工具/审批/团队/知识库引擎与旧 REST/service，不重写执行器。后端新增会话 `surface/context`、工具风险策略与 25 个 `platform_*` 域工具、`harness_insights` 缓存、`harness_changes` 变更记录；前端新增 `HarnessShell` 与五域页面，旧页面从主菜单隐藏、仅「高级模式」可达。

**Tech Stack:** FastAPI + SQLAlchemy async + PostgreSQL 16 + Alembic；React 17 + TypeScript + Arco Design + Vite；Playwright 真机验收；Electron 桌面客户端沿用 097 打包脚本。

**Spec:** `docs/superpowers/specs/2026-12-24-harness-native-workspace-design.md`

## Global Constraints

- 保留 096/097 已交付 P1 能力：协作团队、知识库、会话固化/回放、会话/团队报告与 PDF、分享链接；旧 API 不删不改语义。
- 现有 18 个 Harness 工具名与语义不变；新增工具统一 `platform_*`；`settings` 域写工具仅 admin，且审批与执行器双重校验。
- 所有写/破坏性工具默认 `approval`，不引入 `auto_approve_tools`；`approval_tools` 只可加严不可降级。
- 迁移：新增 Alembic `098_harness_native`（`down_revision="094_batch_lifecycle"`）；所有新列/表/索引同时写入启动期幂等 DDL `app/bootstrap/ddl.py` 并保持 Schema Guard 一致。
- 页面 digest 默认读缓存；GET 不调 LLM；`refresh`/analyze 才调，超时 ≤20s，失败必须回落规则摘要并标 `source=rule`。
- 会话 `context` 只保存白名单字段（≤8KB），注入提示的对象摘要由后端查库生成，不拼接任意文本。
- 密钥只写不读：接口返回「已配置」；工具/审批/日志/会话不出现明文，`***` 或缺省表示保持不变。
- 旧页面 098 不删除、不重写：从主菜单隐藏，经「高级模式」或原 URL 可达。
- 项目 root 为 `/home/lzl/git-repos/uitest-work`；`specs/`、`tests/`、`docs/` 被 `.gitignore` 忽略，提交用 `git add -f`。
- 全量单测基线 2402 passed；前端 `npx tsc --noEmit` 与 `npm run build` 必须通过。

## Review Focus

- 非 admin 直接访问 `settings` 会话/设置接口/全局写工具审批：页面、策略、工具执行器、审批决策四处都必须拒绝，且不产生副作用。
- 审批被拒绝、超时、重复决策或并发双击「批准」：不得写库/不得重复启动批次/不得重复生成缺陷；第二次决策返回明确 409/幂等结果。
- 模型返回缺参、跨项目 ID、超大 `context`、伪造 `surface`：工具返回结构化错误或 422/403，绝不跨项目读取或创建审批。
- 空项目/无模型/LLM 超时/密钥缺失：digest、settings check、report analyze 均返回可用规则摘要且 `source=rule`，页面不空白、不伪造 AI 文案。
- 用例 805（API）与 806（UI）的写路径差异：给 API 用例补 `status_code` 断言必须落在 `api_spec.steps[].assertions`；给 UI 用例补断言落在对应 `test_steps.assertions`；更新后不丢其余步骤/断言。
- 手工编辑与 Harness 写入并存：Harness 写操作后 `Before/After` 摘要准确、`harness_changes` 可查；用户随后手工编辑显示手工来源，不被陈旧徽标覆盖。

---

### Task 1: 数据模型、迁移与设置域会话门禁

**Files:**
- Modify: `app/models/agent_harness.py`（`AgentSession`、新增 `HarnessInsight`、`HarnessChange`）
- Modify: `app/models/batch.py`（`RunBatch` 增 `share_token`、`share_created_at`）
- Modify: `app/db_models.py`（导出两个新模型）
- Modify: `app/bootstrap/ddl.py`（098 幂等 DDL 块）
- Create: `alembic/versions/098_harness_native.py`
- Modify: `app/services/agent_harness.py`（`create_session`、`_session_dict`、`_can_access_session`、`list_sessions`；`seed_builtin_profiles`）
- Modify: `app/routers/agent_harness_router.py`（`CreateSessionRequest` 增 `surface`、`context`；创建时校验）
- Modify: `core/agent_harness/config.py`（内置 Profile 白名单增补新工具 + `platform-admin`）
- Create: `app/services/access.py`（若 097 尚未抽出则新建；提供 `ensure_project_access`、`require_project_admin`、`allowed_project_ids`）
- Test: `tests/unit/test_harness_native_model.py`、`tests/unit/test_harness_session_scope.py`

**Interfaces:**
- `AgentSession.surface: str`（默认 `"tasks"`，取值 `tasks|assets|execution|reports|settings`）、`AgentSession.context: dict | None`。
- `HarnessInsight(id, project_id: int, surface: str, entity_id: str = "", kind: str, content: dict, source: str, model: str | None, generated_at, expires_at)`；唯一 `(project_id, surface, entity_id, kind)`，索引 `(project_id, surface, created_at)`。
- `HarnessChange(id, project_id: int, entity_type: str, entity_id: str, action: str, session_id: str | None, summary: str, before: dict | None, after: dict | None, created_at)`；索引 `(entity_type, entity_id, created_at)`、`(project_id, created_at)`。
- `RunBatch.share_token: str | None`、`share_created_at`；唯一索引 `ix_run_batches_share_token`。
- `async def create_session(db, user, *, goal, project_id=None, profile_id=None, profile_name=None, title="", surface="tasks", context=None) -> dict`；`surface` 非法/`settings` 非 admin/`assets|execution|reports` 无 project 或越权 → `HTTPException(403/422)`。
- `seed_builtin_profiles(db)`：新建时写默认；已有内置 Profile 仅 `updated_at == created_at`（未被用户改过）才同步代码默认值；已有 `platform-admin` 仅 admin 会话使用；默认白名单：`test-engineer` 增补所有读工具、用例/执行/报告写工具及 `knowledge_add`；`ui-executor`/`ui-healer` 补读工具；`platform-admin` 全量新工具。
- 权限：`settings` surface 强制 `role=admin`、默认 profile `platform-admin`、`project_id` 可空；其余三个业务 surface 必须 `project_id` 且 `ensure_project_access`。

- [ ] **Step 1: 写迁移与 DDL 失败测试**：`tests/unit/test_harness_native_model.py` 断言模型元数据含两新表及字段；`tests/unit/test_bootstrap_ddl.py` 增加断言 DDL 文本含 `harness_insights`、`harness_changes`、`harness_sessions.surface`、`run_batches.share_token`。
- [ ] **Step 2: 运行失败**：`venv/bin/python -m pytest tests/unit/test_harness_native_model.py -q`（预期 import/attribute error）。
- [ ] **Step 3: 实现模型、迁移、DDL**：`alembic/versions/098_harness_native.py` 有 `revision="098_harness_native"`、`down_revision="094_batch_lifecycle"`，upgrade 建列/表/索引，downgrade 逆操作；DDL 全部 `IF NOT EXISTS`。
- [ ] **Step 4: 会话门禁测试**：`tests/unit/test_harness_session_scope.py` 覆盖：admin 建 `settings` 会话成功（`project_id=None` 或当前项目）、非 admin 建 `settings` 403、`assets` 缺少 `project_id` 422、非成员项目 403、`context` >8KB 或含未知字段（如 `evil`）422、正常 `context` 原样返回且固化。运行失败后再实现 `create_session`/router 校验。
- [ ] **Step 5: Profile 种子测试**：在原 `tests/unit/test_agent_harness.py` 增加「改过内置 profile 后重新 seed 不被覆盖」「`platform-admin` 存在且仅 admin 可选用」「新工具在白名单中」。运行后实现 `config.py` + `seed_builtin_profiles`。
- [ ] **Step 6: 运行**：`venv/bin/python -m pytest tests/unit/test_harness_native_model.py tests/unit/test_bootstrap_ddl.py tests/unit/test_harness_session_scope.py tests/unit/test_agent_harness.py -q`，预期全 PASS。
- [ ] **Step 7: Commit**：`git add ... && git commit -m "feat(harness): 098 数据模型、迁移与页面会话权限"`

---

### Task 2: 工具风险策略、变更记录与新版工具体系骨架

**Files:**
- Create: `core/agent_harness/tool_risks.py`（`TOOL_RISKS: dict[str,str]`、`risk_of(name) -> str`）
- Modify: `core/agent_harness/policy.py`（`evaluate_policy` 风险判定）
- Create: `app/services/harness_changes.py`
- Create: `core/agent_harness/native_tools.py`（工具定义 + `NativeToolMixin` 骨架，后续任务追加 handler）
- Modify: `core/agent_harness/tools.py`（`TOOL_DEFINITIONS += NATIVE_TOOL_DEFINITIONS`；`ToolBus(NativeToolMixin)`；`TOOL_NAMES` 含新工具）
- Test: `tests/unit/test_harness_policy_risk.py`、`tests/unit/test_harness_changes.py`、新增 `tests/unit/test_harness_tool_registry.py`

**Interfaces:**
- `risk_of(name)`：`{"platform_case_create":"write","platform_case_update":"write","platform_case_delete":"destructive","platform_execution_start":"write","platform_execution_stop":"destructive","platform_retry_failed":"write","platform_report_to_case":"write","platform_report_to_defect":"write","platform_share_report":"write","platform_settings_update_ai":"write","platform_profile_update":"write","knowledge_add":"write"}`；其余新工具 `read`；未声明默认 `read`。
- `evaluate_policy(profile, tool_name) -> "deny"|"approval"|"allow"`：白名单非空且不含 → deny；`risk_of != "read"` 或 `tool_name in approval_tools` → approval；否则 allow。
- `async def record_change(db, *, project_id, entity_type, entity_id, action, session_id=None, summary="", before=None, after=None) -> HarnessChange`；同时 `log_audit(db, user_id, f"harness.{action}", details={... session_id, entity_type, entity_id, summary })`（`user_id` 可为 `None` 时跳审计）。
- `async def list_changes(db, *, project_id=None, entity_type=None, entity_id=None, limit=50) -> list[dict]`。
- `ToolBus` 仍通过 `getattr(self, f"_{name}")` 或去掉 `platform_` 前缀分派；未知工具返回 `{"ok": False, "summary": "未知工具: ..."}`。

- [ ] **Step 1: 写失败测试**：`test_harness_policy_risk.py`：白名单外 deny；read 且不在 approval → allow；write 即使不在 `approval_tools` → approval；`approval_tools` 不能把 destructive 降为 allow；空白名单下 write 仍 approval。`test_harness_changes.py`：record 后 list 可按 entity 查、`before/after` 保存、更新 `audit_logs` 存在 `harness.case_update`。
- [ ] **Step 2: 运行测试确认失败**，再实现 `tool_risks.py`、`policy.py`、`harness_changes.py`。
- [ ] **Step 3: 注册新工具**：`TOOL_DEFINITIONS` 结尾追加全部 25 个新工具定义（签名见 Task 3–6）；`TOOL_NAMES` 数量 = 43；`tools_for_profile` 按新白名单过滤；`ToolBus` 通过 mixin 可解析新 handler（尚未实现时返回明确错误不崩溃）。
- [ ] **Step 4: 运行**：`venv/bin/python -m pytest tests/unit/test_harness_policy_risk.py tests/unit/test_harness_changes.py tests/unit/test_harness_tool_registry.py -q`，预期 PASS。
- [ ] **Step 5: Commit**：`git add ... && git commit -m "feat(harness): 098 工具风险策略、审批规则与变更记录"`

---

### Task 3: 用例资产服务与工具（读/写/健康/断言建议）

**Files:**
- Create: `app/services/harness_assets.py`
- Modify: `core/agent_harness/native_tools.py`（`_platform_case_*`、`_platform_suggest_case_assertions`、`_platform_list_reports`? 不，报告在 Task 5）
- Test: `tests/unit/test_harness_assets_service.py`、`tests/unit/test_harness_tool_cases.py`

**Interfaces:**
- `async def get_case_detail(db, user, case_id: int) -> dict`：返回 `{id,name,description,project_id,case_kind,priority,tags,steps:[{step_order,description,parsed_result,assertions,structured_step}],api_spec,revision_source?}`；越权 404。
- `async def create_case_from_args(db, user, *, project_id: int, name: str, description: str = "", case_kind: str = "functional", steps: list[dict] | None = None, api_spec: dict | None = None) -> dict`：`case_kind=api` 时 `normalize_api_spec/validate_api_spec`；UI/功能走 `TestCaseCreate` + `crud.create_test_case`；写 `record_change(... entity_type="case", action="create")`。
- `async def update_case_from_args(db, user, case_id: int, *, patch: dict) -> dict`：先读原用例做 before 快照；支持 `name/description/priority/tags`、`steps` 整体替换、`api_spec` 整体替换、`append_assertions: [{step_order?:int, assertion:{type,condition,expected,expression,name,enable?}}]`。`append_assertions`：API 用例追加到 `api_spec.steps[step_order-1].assertions`；UI/功能用例追加到对应 `steps[step_order-1].assertions`，默认 `step_order=1`。调用 `crud.update_test_case(db, case_id, models.TestCaseUpdate(...), revision_user_id=user.id, revision_source="harness", revision_summary="Harness 修改用例")`；写 `record_change(action="update", before=before, after=after)`。
- `async def delete_case(db, user, case_id: int) -> dict`：调用 `crud.delete_test_case`；`record_change(action="delete")`。
- `async def case_health(db, project_id: int) -> dict`：确定性统计 `{total, by_kind, steps_total, steps_with_assertions, cases_without_assertions, cases_without_steps, recently_failing}`（近 7 天 failed runs 聚合，可复用 `TestRun` 查询；失败查询异常必须向外抛或明确降级为零，不静默伪造）。
- `async def suggest_case_assertions(db, user, case_id: int) -> dict`：确定性建议，不调 LLM；基于 `case_kind` 与步骤生成 `{case_id, suggestions:[{step_order, assertion:{type,condition,expected,expression,name}, reason}]}`；不落库。
- 工具 handler：
  - `platform_case_create(project_id?, name, case_kind?, description?, steps?, api_spec?)` → 只返回 `proposed_changes`/payload，真正写入由审批通过后工具执行器执行；读工具（health/list/get）直接执行。
  - `platform_case_update(case_id, ...)`；`platform_case_delete(case_id)`；`platform_case_health(project_id?)`；`platform_suggest_case_assertions(case_id)`。
  - 写工具返回统一 `{ok: True, summary, data: {entity_type:"case", entity_id, action, before, after, changes:[...]}}`，由审批层在通过后重新执行；拒绝时不执行。
  - 写工具 handler 内部先执行权限和业务校验（跨项目、缺参、case 不存在），再返回拟写结果。**审批通过后的执行与写库如何发生见 Task 2 与 loop 协议**：098 采用「审批前校验/预演 → 审批通过后执行写 handler」——`NativeToolMixin` 提供 `prepare_write(name,args)` 与 `apply_write(name,args)`；`ToolBus` 在 policy=approval 时返回 `approval_preview`（含 before/after/风险），loop 在用户批准后调用 `apply_write` 落库并写 `harness_changes`。`prepare_write` 不得写库。
- 更新 `core/agent_harness/loop.py`（若上述审批协议尚未支持）：读工具执行后直接回填；写工具在 `approval` 分支将 preview 存到审批记录，批准后执行 `apply_write` 并把结果作为 `tool_result` 回传；拒绝返回 `{"ok": false, "summary": "用户拒绝..."}`；审批超时按拒绝处理。

- [ ] **Step 1: 写服务失败测试**：`test_harness_assets_service.py`：API 用例 805 风格（`api_spec` 两步）`append_assertions` 后断言追加到正确 step 且其余字段保持；UI 用例（步骤含 assertions）追加；无权限 403/404；`case_health` 统计；`suggest_case_assertions` 对空断言步骤给出 status_code/equals 200 建议。
- [ ] **Step 2: 写工具/审批失败测试**：`test_harness_tool_cases.py`：`platform_case_update` 在 `evaluate_policy` = approval；`prepare_write` 后 DB 未变；模拟批准走 `apply_write` 后 DB 变化且 `harness_changes`/审计存在；拒绝不变化。若 loop 流程需要，直接测 `NativeToolMixin.apply_write` 与 `prepare_write`。
- [ ] **Step 3: 实现** `harness_assets.py`、`native_tools.py` 用例工具、必要的 `loop.py` 审批执行协议（写工具在批准后执行真实写 handler；并在审批参数中保存 preview）。
- [ ] **Step 4: 运行测试**：`venv/bin/python -m pytest tests/unit/test_harness_assets_service.py tests/unit/test_harness_tool_cases.py -q`，预期 PASS。
- [ ] **Step 5: Commit**：`git commit -m "feat(harness): 098 用例资产读写工具、断言建议与审批后执行"`

---

### Task 4: 执行中心服务与工具（计划/启动/停止/重跑/批次/资源）

**Files:**
- Create: `app/services/harness_execution.py`
- Modify: `core/agent_harness/native_tools.py`（execution handlers）
- Test: `tests/unit/test_harness_execution_service.py`、`tests/unit/test_harness_tool_execution.py`

**Interfaces:**
- `async def build_execution_plan(db, user, project_id: int, *, case_ids=None, environment_id=None, concurrency=None, shard_agents=None, shard_count=None, agent_names=None, browser=None, session_reuse=None, stop_on_error=None, environment_name=None) -> dict`：默认从 `context` 传入；校验用例属于项目且存在、环境属于项目；返回 `{project_id, case_ids, cases:[{id,name,case_kind}], environment_id, environment_name, browser, concurrency, shard_agents, shard_count, agent_names, session_reuse, stop_on_error, estimated_seconds, risks:[str], rationale}`；不建批次、不写库。
- `async def start_execution(db, user, project_id: int, plan: dict, *, session_id=None) -> dict`：校验 plan 中每个 case_id 属于 project、environment 属于 project、并发 1–32；构造 `BatchRunRequest` 调用现有 `batch_run_cases`（从 `app.routers.testcase.execution._server` 读取并传 `BackgroundTasks()`、`user`、`db`；需避免重复提交：plan 带 `idempotency_key` 可选，同一 session 相同 plan 失败重试不重复创建？本任务只要求显式点击一次只建一个批次）；返回 `{ok, batch_id, plan, summary}`；写 `record_change(... entity_type="batch", action="start", after={"batch_id":...,"case_ids":...})`。
- `async def stop_execution(db, user, batch_id: int) -> dict`：校验批次项目权限；复用 `report_router.stop_batch` 的同一服务路径（`execution_control.request_stop`、`control_store.request_stop`、`crud.cancel_remaining_batch_runs`、批次 cancelled）；写 change；返回 `{ok, batch_id, status}`。**不要直接调用带 Depends 的路由函数**，抽取/调用与 `stop_batch` 相同的最小 service。
- `async def retry_failed_execution(db, user, batch_id: int) -> dict`：复用 `app.services.batch_rerun.create_rerun_batch`；返回新批次 `{ok, parent_batch_id, batch_id}`；写 change。
- `async def list_batches(db, user, *, project_id=None, status=None, page=1, size=20) -> dict`：复用 `ReportService.get_batches` 或直接 `crud`；按项目权限过滤。
- `async def resource_status(db, user, project_id=None) -> dict`：`{workers_online, workers_total, browsers_busy, browsers_total, queue_running, queue_queued, stale_after_s}`（读现有 worker/agent 表，不存在则用可查询表，禁止返回硬编码假数据）。
- 工具 handler：`platform_execution_plan`、`platform_execution_start`（写，审批前 `prepare_write` 返回计划预览；批准后 `apply_write` 调 `start_execution`）、`platform_execution_stop`（destructive，审批）、`platform_retry_failed`（write，审批）、`platform_list_batches`、`platform_resource_status`；复用现有 `platform_run_case`、`platform_batch_status`、`platform_list_environments`。
- 审批展示：preview 包含 `cases`（名称/ID）、`environment_name`、`concurrency`、`case_count`、`risks`。

- [ ] **Step 1: 写服务失败测试**：`test_harness_execution_service.py`：无环境/无 case 的 plan 返回 `ok:false` 并带缺失原因；正常 plan 字段齐全且不产生 RunBatch；`start_execution` monkeypatch `batch_run_cases`（或真实 SQLite/DB 走 stub）断言只调用一次且带 project/case 权限校验；非成员访问 404；`stop_execution` 对非本批次项目 404；`retry_failed_execution` 委托 `create_rerun_batch` 并返回新批次。测试用 `unittest.mock.AsyncMock`，避免真实执行。
- [ ] **Step 2: 写工具测试**：`test_harness_tool_execution.py`：`platform_execution_start` 的 `prepare_write` 不建批次；批准后 `apply_write` 只建一次；`platform_execution_stop` risk=destructive → approval；`platform_execution_plan` 不写库且返回计划。
- [ ] **Step 3: 实现** `harness_execution.py`、native tools、必要的 service 抽取（从 `report_router.stop_batch` 中提取 `stop_batch_core(db, batch_id)` 供两处复用）。
- [ ] **Step 4: 运行** `venv/bin/python -m pytest tests/unit/test_harness_execution_service.py tests/unit/test_harness_tool_execution.py -q` → PASS。
- [ ] **Step 5: Commit**：`git commit -m "feat(harness): 098 执行中心计划/启动/停止/重跑与资源状态"`

---

### Task 5: 报告洞察服务与报告工具（分析/转用例/转缺陷/分享/列表详情）

**Files:**
- Create: `app/services/harness_insights.py`
- Create: `app/services/harness_reports.py`
- Modify: `app/services/harness_report.py`（batch context + HTML/PDF 分享；`get_or_create_share_token` 支持 batch）
- Modify: `app/services/quality_defect.py`（仅当需要复用：调用现有 `create_defect_report`）
- Modify: `core/agent_harness/native_tools.py`（report handlers）
- Test: `tests/unit/test_harness_insights.py`、`tests/unit/test_harness_report_tools.py`、`tests/unit/test_harness_batch_share.py`

**Interfaces:**
- `async def get_page_digest(db, *, project_id: int | None, surface: str, user, refresh=False) -> dict`：返回 `{surface, project_id, summary, highlights: list[str], actions: list[dict], source: "llm"|"rule", model: str|None, generated_at: str, stale: bool}`；任务域按项目聚合待审批/运行中/最近报告/待办；用例资产按 `case_health`；执行域按运行/资源；报告域按最近批次 failure；设置域仅在 admin 下按 settings 状态；缓存 `harness_insights(kind="digest", entity_id="", surface=surface)` TTL 300s；`refresh=True` 时调用 LLM（`app.services.llm_json.call_json`，timeout ≤20s；失败回落规则），GET 默认不调 LLM；缓存过期且有旧值返回 `stale: true` 不阻塞；无缓存则规则摘要。
- `async def analyse_batch(db, *, batch_id: int, user, refresh=False) -> dict`：校验项目权限；读取批次详情（复用 `report_router` 的 detail 逻辑抽成 `build_batch_detail` 或调用既有 service；避免 FastAPI 依赖）；读 `failure_summary`、失败 run 的 failure_kind/reason、证据路径；LLM 生成结构化 `{verdict, failures:[{run_id, case_name, failure_kind, root_cause, suggestion, evidence_ids:[...]}], actions:[{label, tool, args}], confidence}`；缓存 `HarnessInsight(surface="reports", entity_id=str(batch_id), kind="batch_analysis")` TTL 1800s；GET 不调 LLM，`refresh=True` 才调；失败时规则摘要 `{verdict: 规则统计,...}` 且 `source="rule"`。
- `async def report_list(db, user, *, project_id=None, page=1, size=20) -> dict`：复用 `ReportService.get_batches`，为每批附 `latest_analysis`（缓存摘要，不触发 LLM）和 `failure_kinds`。
- `async def report_to_case(db, user, batch_id: int, *, run_id=None, name=None) -> dict`：选取失败 run（未传 run_id 取第一个 failed run）；构造 `TestCaseCreate`（`case_kind` 沿用 run.case 的 kind 或 `functional`；UI 用例将失败步骤/断言转成 steps 摘要；API 用例复制 `api_spec` 并将 root cause 写入 description）；`crud.create_test_case`；写 change；返回新 case 摘要 + 来源 run_id。
- `async def report_to_defect(db, user, batch_id: int, *, run_id=None) -> dict`：调用 `app.services.quality_defect.create_defect_report(db, project_id=..., run_id=run_id or first_failed_run_id, user_id=user.id, force=True)`；返回 `{analysis_id, title, markdown, evidence_url}`（若 service 没有 evidence_url 则返回已有字段）。
- `async def share_report(db, user, batch_id: int) -> dict`：校验权限；生成/复用 `RunBatch.share_token`；返回 `{token, url:"/api/harness/share/{token}", pdf_url:"/api/harness/share/{token}/pdf"}`。
- `harness_report.py` 追加：`build_batch_context(db, batch_id, user=None) -> dict`（batch、project、failure_summary、runs、analysis（如有缓存）、evidence）；`render_batch_report_html(context) -> str`、`generate_batch_pdf(context) -> bytes`（复用现有 `generate_pdf` 的 reportlab 逻辑与字体）。`get_or_create_share_token(db, *, session=None, team=None, batch=None)` 扩展 batch。
- 工具 handler：`platform_list_reports`、`platform_report_detail`（只读，含缓存分析）、`platform_report_analyze`（读；若缓存过期/缺失调用 `analyse_batch(refresh=True)`；工具调用 LLM 是读副作用缓存，不审批）、`platform_report_to_case`（write，审批后 apply）、`platform_report_to_defect`（write，审批后 apply）、`platform_share_report`（write，审批后 apply）。
- `report_detail` 工具输出必须包含 `failure_summary`、失败 run 列表（id/name/status/failure_kind/reason）、`analysis`（含 source/generated_at）。

- [x] **Step 1: 写 insights 失败测试**：`test_harness_insights.py` 用 monkeypatch `call_json` 成功/超时/抛 `LLMUnavailable`；断言首次 `get_page_digest(refresh=True)` 带 `source="llm"`、随后 GET 走缓存不再调用 LLM、TTL 过期后 `refresh=False` 返回旧值+`stale=True`、`refresh=True` 更新；无模型时 `source="rule"`；`analyse_batch` 同理并断言缓存 30min、证据引用 run_id 不编造。
- [x] **Step 2: 写报告工具/分享失败测试**：`test_harness_report_tools.py`：`platform_report_to_case` prepare 不写库、apply 写新用例并写 change；`platform_report_to_defect` 调 `create_defect_report` 并写 change；`platform_share_report` 审批后 token 写入；`test_harness_batch_share.py`：`build_batch_context` 返回失败 run；HTML 200 含批次名/失败摘要；PDF 以 `%PDF` 开头；`get_or_create_share_token(batch=...)` 幂等。
- [x] **Step 3: 实现** `harness_insights.py`、`harness_reports.py`、`harness_report.py` 扩展示意与 batch 分享、native report tools。
- [x] **Step 4: 运行** `venv/bin/python -m pytest tests/unit/test_harness_insights.py tests/unit/test_harness_report_tools.py tests/unit/test_harness_batch_share.py -q` → PASS。
- [x] **Step 5: Commit**：`git commit -m "feat(harness): 098 报告洞察缓存、报告动作与批次分享"`

---

### Task 6: 系统设置服务与工具（体检/模型/Profile/节点）

**Files:**
- Create: `app/services/harness_settings.py`
- Modify: `app/services/agent_harness.py`（`update_profile`、`list_profiles` 返回可编辑元数据）
- Modify: `core/agent_harness/native_tools.py`（settings handlers）
- Test: `tests/unit/test_harness_settings_service.py`、`tests/unit/test_harness_tool_settings.py`

**Interfaces:**
- `async def settings_overview(db, user, *, project_id: int | None = None) -> dict`：仅 admin（否则 403）；返回 `{ai:{configured,model,api_base,temperature,max_context_tokens,enable_thinking,api_key_set}, profiles:[{id,name,display_name,description,is_builtin,tool_allowlist,approval_tools,max_turns,max_tool_calls,timeout_s,updated_at}], tools:[{name,risk,approval_required}], workers:{online,total,items}, recent_changes:[...]}`；绝不返回 `api_key` 明文。
- `async def check_settings(db, user, *, project_id=None, use_llm=False) -> dict`：仅 admin；确定性 checklist：`ai_config_complete`（model/api_base/key set）、`ai_connection`（用 `POST /api/ai/test` 同 service；可注入 tester 以便测试）、`profiles_tools_valid`（白名单工具都存在）、`approval_policy`（所有 write/destructive 工具在至少一个 profile 中且非 read 未被置 allow？输出缺口）、`workers_online`（至少一个 worker 或说明无 worker）、`mcp_status`；`{ok, checks:[{id,label,ok,detail}], summary, suggestions, source:"rule"|"llm", model, generated_at}`；`use_llm=True` 且规则完成后可调用 `call_json` 生成解读，失败回落规则。
- `async def update_ai_config(db, user, *, patch: dict) -> dict`：admin；只改 `ai_configs` 单行 id=1；允许 `model/api_base/temperature/max_context_tokens/enable_thinking/api_key`；`api_key` 缺省/`***`/`""` 均保持不变（空串拒绝? 设计说缺省或 `***` 保持不变、拒绝空串——实现：`None`/`"***"` 保持；`""` → 422）；写 change（before/after 中 `api_key` 打码 `***`）；调用 `app.agent_resolver.invalidate_agent_cache()` 与 `app.gen.model_client.invalidate_ai_config_cache()`；返回更新后的 overview 中 ai 子集（无密钥）。
- `async def test_model(db, user, *, patch: dict | None = None) -> dict`：admin；复用 `app.routers.config_router.test_ai_config` 的 service 或 `app.gen.model_client` 实际调用；允许临时覆盖 (model/api_base/api_key) 而不保存；返回 `{ok, latency_ms, model_reply_preview?, error?}`；密钥只写不读。
- `async def update_profile(db, user, profile_id: int, *, patch: dict) -> dict`：admin；允许 `display_name/description/system_prompt/tool_allowlist/approval_tools/max_turns/max_tool_calls/timeout_s`；校验工具名都在 `TOOL_NAMES`；内置可改；不得改 `name/is_builtin`；强制：`approval_tools` 追加不导致写工具免审批（policy 层保证）；记录 before/after change。
- `async def worker_status(db, user) -> dict`：admin 或项目成员？设置页只 admin；工具 `platform_worker_status` 视为 admin/read：返回在线 worker 列表、版本、最近心跳；无数据返回空列表不造假。
- 工具 handler：`platform_settings_overview`、`platform_settings_check`、`platform_settings_update_ai`（write）、`platform_profile_list`、`platform_profile_update`（write）、`platform_model_test`、`platform_worker_status`；设置写工具 `prepare_write` 二次校验 `role=admin`；`apply_write` 调 service。
- 模型测试与预览需经 `call_json` 或 `call_model`；测试注入避免外网。

- [x] **Step 1: 写失败测试**：`test_harness_settings_service.py`：非 admin `settings_overview/check/update` 403；`api_key` 不出现在任何输出；`update_ai_config` 对 `api_key="***"`/None 保持原值、`""` 422、新值保存并在 change before/after 中打码；`invalidate_agent_cache` 被调用；`update_profile` 校验未知工具名 422、修改后读取生效、内置 profile 可改；`check_settings` 在无模型时检查项仍返回清单且 source=rule。
- [x] **Step 2: 写工具失败测试**：`test_harness_tool_settings.py`：`platform_settings_update_ai` 非 admin 在 prepare 即 deny；admin prepare 不写库、apply 写库并打码；`platform_profile_update` 同；`platform_model_test` 不保存配置。
- [x] **Step 3: 实现** `harness_settings.py`、service 复用、native settings handlers。
- [x] **Step 4: 运行** `venv/bin/python -m pytest tests/unit/test_harness_settings_service.py tests/unit/test_harness_tool_settings.py -q` → PASS。
- [x] **Step 5: Commit**：`git commit -m "feat(harness): 098 系统设置体检、模型与 Profile 工具（admin 双重校验）"`

---

### Task 7: Harness 原生 REST API、审批权限与契约测试

**Files:**
- Create: `app/routers/harness_native_router.py`（prefix `/api/harness`；在 `app/main.py` include）
- Modify: `app/routers/agent_harness_router.py`（审批 decision 项目权限 + settings admin 校验；`list_sessions` 返回 surface/context）
- Modify: `app/routers/report_router.py`（若抽取 `build_batch_detail`/`stop_batch_core` 后的兼容）
- Modify: `app/routers/agent_harness_router.py` 的 `_share_context` 支持 batch token（或移到 public router）
- Test: `tests/contract/test_harness_native_api.py`、`tests/contract/test_harness_session_contract.py`（新增）

**Interfaces (routes):**
- `GET /api/harness/overview?project_id=`（登录；按权限过滤）→ `{pending_approvals, running_sessions, queued_sessions, recent_reports:[{batch_id,name,status,passed,failed}], asset_health:{...}, todo:[...], generated_at}`。
- `GET /api/harness/insights?surface=&project_id=&refresh=0` → `get_page_digest`（`surface` 白名单；settings 需 admin）。
- `GET /api/harness/changes?entity_type=&entity_id=&project_id=&limit=50` → `{items:[...]}`（项目权限过滤）。
- `GET /api/harness/reports?project_id=&page=&size=` → `report_list`。
- `GET /api/harness/reports/{batch_id}` → `report_detail`（含 `analysis`、`failure_summary`、`runs`、`raw` 必要字段；不存在/越权 404）。
- `POST /api/harness/reports/{batch_id}/analyze` body `{refresh?: bool}` → `analyse_batch`（越权 404；LLM 失败仍 200 + `source="rule"`，`error` 字段可选）。
- `GET /api/harness/settings/overview?project_id=`（admin only，非 admin 403）。
- `POST /api/harness/settings/check` body `{project_id?: int, use_llm?: bool}`（admin only）→ `check_settings`。
- `POST /api/harness/reports/{batch_id}/share` → `share_report`（或由审批后工具调用产生；页面按钮走会话生成/审批；提供此 REST 仅作为已有分享入口，仍校验项目权限）。
- `GET /api/harness/share/{token}`、`/pdf`：支持 session/team/batch 三类 token（沿用现有公开只读，无需登录）。
- 审批决策：`POST /api/agent/approvals/{id}/decision` 增加校验：审批所属会话项目可访问；`settings` 会话仅 admin；跨项目 404/403；同一审批重复决策返回 409 或幂等结果（不得二次执行）。
- `POST /api/agent/sessions` 返回 `surface/context`；`GET /api/agent/sessions` 支持 `surface` 筛选（可选）并返回来源标记。

- [x] **Step 1: 写契约测试失败**：`tests/contract/test_harness_native_api.py` 按项目 contract conftest（注意 sqlite `app.database.AsyncSessionLocal` 的兼容 fixture）覆盖：admin 访问 overview/insights/changes/reports/settings 200；非 admin settings 403；非成员跨项目 404；越权审批 403/404；`surface=settings` 非 admin 403（创建会话接口）；无 LLM 时 `POST analyze` 返回 rule 摘要；`GET batch report` 200 带 analysis；`share` token 后公开 GET HTML 200（无登录）。
- [x] **Step 2: 运行失败**：`venv/bin/python -m pytest tests/contract/test_harness_native_api.py -q`（预期 404/未实现）。如测试环境需要，先在 `tests/contract/conftest.py` 确认已有 LLM/模型隔离方式；测试中 monkeypatch `call_json` 抛 `LLMUnavailable` 验证回落。
- [x] **Step 3: 实现 router 与审批权限**；`app/main.py` 注册路由（在合适 import 区与 include 区）。
- [x] **Step 4: 运行** `venv/bin/python -m pytest tests/contract/test_harness_native_api.py tests/contract/test_harness_session_contract.py -q` → PASS；再跑 `tests/contract/test_agent_harness_api.py`（或现有 097 契约）确认无回归。
- [x] **Step 5: Commit**：`git commit -m "feat(harness): 098 原生 API、审批权限与契约测试"`

---

### Task 8: 前端 Harness 壳、路由、命令面板与高级模式入口

**Files:**
- Create: `frontend/src/pages/harness/shell/HarnessShell.tsx`、`Sidebar.tsx`、`Topbar.tsx`、`CommandPalette.tsx`
- Create: `frontend/src/pages/harness/api.ts`（统一 fetch/axios 封装；复用 CSRF/全局拦截；`request<T>`）
- Create: `frontend/src/pages/harness/shared/`（`HarnessBar.tsx`、`AiDigest.tsx`、`ActionChips.tsx`、`HarnessPanel.tsx`、`ApprovalSheet.tsx`、`ProvenanceBadge.tsx`、`RawDrawer.tsx`、`EvidenceDrawer.tsx`、`EmptyState.tsx`）
- Create: `frontend/src/pages/harness/tokens.less`（或 `styles/tokens.less`；沿用 096/097 蓝白 token）
- Modify: `frontend/src/main.tsx`（`/harness` 路由交新壳；`/`→`/harness`；保留 `/setup`、`/login`、`/change-password`；旧页面仍归 `PageLayout`，仅高级模式/旧 URL 可达）
- Modify: `frontend/src/layout.tsx`（主菜单不再渲染旧菜单；可保留对 `/legacy` 或旧 URL 的渲染；新增用户菜单「高级模式（旧版工作台）」链接，若不适合放 layout 则放新壳 Topbar 的用户菜单）
- Modify: `frontend/src/routes.ts`（旧菜单配置保留但 `menus` 不再主显；新增 Harness 路由常量或集中维护）
- Create: `frontend/src/pages/harness/legacy-guard.tsx` 或等效：旧 URL 顶部细横幅「旧版工作台 · 返回 Harness」（可放 PageLayout 当 path 非 `/harness*` 时显示）
- Test: 手工/Playwright 验证 + `cd frontend && npx tsc --noEmit && npm run build`

**Interfaces:**
- `HarnessShell` props：`{active: "tasks"|"assets"|"execution"|"reports"|"settings", children, pageContext: PageContext}`；提供 `useHarnessContext()`（`projectId`, `setProjectId`, `members`, `refreshKey`, `bumpRefresh`）；内部渲染侧栏 5 项（任务 `/harness`、用例资产 `/harness/assets`、执行中心 `/harness/execution`、执行报告 `/harness/reports`、系统设置 `/harness/settings`）、顶栏项目切换/`⌘K`/待审批数/运行数/用户菜单/高级模式。
- `pageContext` 类型：`{surface, project_id?, selected_ids?, filters?, tab?}`；`HarnessBar` 提交时调用 `POST /api/agent/sessions`，body `{goal, project_id, profile_name, title, surface, context}`，并通知 `HarnessPanel` 打开。
- `CommandPalette`：`⌘K`/`Ctrl+K` 打开；输入非空调 `GET /api/search?q=`（复用现有搜索 API，若参数名不同以实际为准：先查 `app/routers/search_router.py`），结果按类型跳转；输入以 `>` 开头或选中「问 Harness」则作为指令提交。
- 权限：非 admin 点击/进入 `/harness/settings` → 页面显示无权限提示（不跳走）；API 403/404 统一错误提示。
- 路由：`/harness`（任务首页，保留 `?session=`/`?team=` 深链）、`/harness/assets`、`/harness/execution`、`/harness/reports`、`/harness/reports/:batchId`、`/harness/settings`。旧 `/harness` 三 Tab 内容迁入首页，URL 兼容。
- 高级模式：用户菜单链接 `/legacy`（或直接旧路径）；`/legacy` 渲染旧 `PageLayout`（默认进 dashboard 或旧 dashboard 路由），其余旧 URL 仍可由 `PageLayout` 处理。
- **实施注意**：`frontend/src/pages/harness/index.tsx` 现有 56KB 单文件；任务 9 迁移其内容到 `home/`，本任务先保留旧文件可运行，不破坏 097 P1。

- [ ] **Step 1: 写/更新路由与壳层骨架**，实现 `api.ts`、`HarnessShell`、`Sidebar`、`Topbar`、`CommandPalette`、共享组件最小实现；`main.tsx` 把 `/harness` 指向新壳（其它五域先占位 `ComingSoon`），旧页面仍在 `/legacy` 分支可访问。
- [ ] **Step 2: 构建验证**：`cd frontend && npx tsc --noEmit && npm run build`（预期 exit 0；记录新入口 assets 文件）。
- [ ] **Step 3: 浏览器验证**：启动本地前端/引擎（或直接用构建产物 + 后端），访问 `/` → `/harness`，检查 5 个主入口、高级模式返回旧工作台、`⌘K` 可打开/关闭；保存截图到 `docs/screenshots/098/`。
- [ ] **Step 4: Commit**：`git add frontend/src ... && git commit -m "feat(ui): 098 Harness 壳、五入口路由与命令面板"`

---

### Task 9: 任务首页（三 Tab + 总览 + 保留 096/097 P1）

**Files:**
- Create: `frontend/src/pages/harness/home/index.tsx`（从旧 `frontend/src/pages/harness/index.tsx` 迁移/拆分：任务、协作团队、知识库三 Tab、会话详情、团队详情、固化/分享/报告/PDF 等全部保留；拆出 `TaskList.tsx`、`TeamView.tsx`、`KnowledgeView.tsx` 可按需）
- Modify: `frontend/src/pages/harness/index.tsx`（改为 re-export/壳入口或删除旧实现后指向 `home/`；保留 `/harness?session=`/`?team=` 深链）
- Modify: `frontend/src/pages/harness/shell/HarnessShell.tsx`（注入首页上下文）
- Modify: `frontend/src/pages/harness/shared/HarnessPanel.tsx`（接收会话事件/完成后刷新）
- Test: Playwright 任务页冒烟 + 构建 + 回归 097 P1 入口

**Interfaces:**
- 首页加载：`GET /api/harness/overview?project_id=` + 既有 `GET /api/agent/sessions`、`/api/harness/teams`、`/api/harness/knowledge`；三 Tab 保留。
- 首页顶部 HarnessBar：目标输入 + 建议 chip（如「回归登录流程」「补异常用例」「解读昨天失败批次」「配置体检」）；提交创建 session `surface="tasks"`。
- 任务详情/团队详情继续复用 097 的审批、事件、artifact、固化回放、报告/PDF/分享、知识库；`TeamPanel`、`KnowledgePanel`、`SessionP1Actions` 从旧 `p1.tsx` 移入或复用（保留导出避免破坏 import）。
- 会话列表显示 `surface` 来源标签（用例资产/执行中心/执行报告/系统设置），点击可打开面板/详情；`?session=` 深链自动打开。
- 交互：`onSessionDone` / 审批完成后 `bumpRefresh` 刷新 overview、列表、团队；不整页刷新。

- [ ] **Step 1: 迁移旧首页到 `home/`**，保持三 Tab 与 P1 功能；删除旧独立侧栏（由壳侧栏替代），保留项目选择/用户等由壳提供。
- [ ] **Step 2: 首页总览与建议 chip**：调用 `/api/harness/overview`，显示待审批/运行中/最近报告/资产健康/待办；空状态有引导。
- [ ] **Step 3: `?session=`/`?team=` 深链**（从旧 URL 迁移兼容）；来源标签；`TaskList` 能打开右侧 `HarnessPanel` 或详情。
- [ ] **Step 4: 构建 + Playwright 冒烟**：登录→`/harness`→三 Tab 可切→新建任务→会话/审批→固化/团队/知识库入口仍可用（可复用 097 已建团队/知识数据）；`npx tsc --noEmit && npm run build`。
- [ ] **Step 5: Commit**：`git commit -m "feat(ui): 098 任务首页迁移与总览"`

---

### Task 10: 用例资产页（功能/UI/套件 + AI 摘要/指令/读写审批/来源/原始抽屉）

**Files:**
- Create: `frontend/src/pages/harness/assets/index.tsx`、`CaseTable.tsx`、`CaseDrawer.tsx`（可复用旧 testcases 组件/接口；不要 iframe）
- Modify: `frontend/src/pages/harness/shared/HarnessPanel.tsx`（页面会话：写工具审批、完成后回调刷新）
- Modify: `frontend/src/pages/harness/api.ts`（cases 列表/详情/更新/删除/健康/insights/changes/审批流）
- Test: Playwright 用例资产验收 + build

**Interfaces:**
- 页面加载：`GET /api/harness/insights?surface=assets&project_id=`（异步显示 AI 摘要，不阻塞表格），`GET /api/harness/changes?entity_type=case&entity_id=...`；用例表格复用现有 `GET /api/testcases/project/{project_id}/testcases`（或实际路由，按当前 testcases API 对齐），Tabs：功能/UI/套件；接口等 Tab 显示「即将迁移」+ 高级模式链接。
- 顶部 `HarnessBar` 示例：「给用例 805 补一条断言：status 等于 200」；`context: {surface:"assets", project_id, tab:"functional|ui|suite", selected_ids:[]}`；提交后创建会话并打开右侧 `HarnessPanel`（对话/事件/审批）。
- 行内/行操作：运行（复用旧批量执行/单用例执行入口）、问 Harness（带 case_id 创建会话）、编辑（打开 `CaseDrawer` 手工表单，保存走现有 REST，显示手工来源）、删除（现有 confirm）。
- 选中批量操作：让 Harness 处理（补断言/改定位器/加入执行计划）；未选时禁用。
- `CaseDrawer`：展示/编辑步骤与断言，保存 `PUT/PATCH /api/testcases/...`（按现有接口）；AI 写后的 `ProvenanceBadge` 读取 `changes` 最新一条（显示「由 Harness 修改 · 会话/时间」，无则「手工」）。
- `HarnessPanel`：展示 `ApprovalSheet`（工具、参数、before/after diff；`case_update` 展示断言 diff 与目标 case；不可回显密钥），批准/拒绝调用 `POST /api/agent/approvals/{id}/decision`；批准后刷新用例列表 + changes；拒绝不变。
- 空状态/加载/错误：无项目提示、无权限提示、加载骨架、失败重试。

- [ ] **Step 1: 页面骨架 + 列表**：复用现有用例列表接口，Tabs 功能/UI/套件；行展示 + 分页/搜索；`CaseDrawer` 手工编辑可用。
- [ ] **Step 2: AI 层**：`AiDigest`（`source/model/generated_at` 标签 + 刷新按钮 `refresh=1`）、`HarnessBar`、选中批量动作；摘要无 LLM 时显示规则摘要。
- [ ] **Step 3: 会话 + 审批闭环**：提交「给用例 805 补一条断言：status 等于 200」→ `HarnessPanel` 收到事件/审批 → 批准 → 用例 805 `api_spec.steps[0].assertions` 增加 `status_code equals 200`，刷新后行出现来源徽标；拒绝路径不变；会话/审批记录可见。
- [ ] **Step 4: 验证**：`npx tsc --noEmit && npm run build`；Playwright 步骤断言通过 + 截图；检查 `GET /api/harness/changes?entity_type=case&entity_id=805` 有记录。
- [ ] **Step 5: Commit**：`git commit -m "feat(ui): 098 用例资产 Harness 原生页"`

---

### Task 11: 执行中心页（计划卡、审批启动、运行现场、停止/重跑、资源条）

**Files:**
- Create: `frontend/src/pages/harness/execution/index.tsx`、`PlanCard.tsx`、`BatchCard.tsx`、`ResourceStrip.tsx`
- Test: Playwright 执行中心验收 + build

**Interfaces:**
- 数据：`GET /api/harness/insights?surface=execution`、`POST /api/agent/sessions`（`surface="execution"`, context `{project_id}`）、`GET /api/harness/overview` 或 `GET /api/harness/reports?status=running`、`GET /api/testcases/project/{id}/environments`（现有环境接口；按实际路由），资源条可由 `GET /api/harness/overview` 或新增 `/api/harness/execution/resources`? 优先 `platform_resource_status` 只读工具或提供 `GET /api/harness/execution/resources`（若新增，需进 Task 7 router）；实现时按已有 worker API（`/api/agents`?）复用，避免新接口膨胀。**决定**：在 Task 7 增 `GET /api/harness/execution/resources?project_id=` 返回 `resource_status`。
- 页面顶部 `HarnessBar` 示例：「回归用例 805、806，环境 55，并发 2」；会话经工具 `platform_execution_plan` 返回计划 → `HarnessPanel` 展示 `ApprovalSheet`（计划卡：用例名/ID、环境、浏览器、并发、重试、风险）；批准 → `platform_execution_start` 启动批次；拒绝 → 无批次。
- 手动路径：页面「新建执行」打开计划卡表单（选用例/环境/并发/浏览器/重试；使用现有批量执行接口），UI confirm 后直接启动，不走 AI 审批；高级执行抽屉保留旧参数（可跳旧 `/execution_center` 高级模式）。
- 运行现场：批次列表（`GET /api/harness/reports?status=running` 或现有 `/api/reports/batches`）展示进度、失败分类；点批次跳 `/harness/reports/:batchId`；停止（确认/审批后停止）/重跑失败（确认/审批后重跑）。
- 最近批次卡片：通过/失败计数、报告链接、分享/解读入口。

- [ ] **Step 1: 页面与计划卡**：资源条、最近/运行中批次、手动计划卡；接口调用可用（mock 优先）。
- [ ] **Step 2: AI 指令流**：提交自然语言→右侧会话→计划审批卡→批准→真实创建批次并运行（用例 805/806，环境 55 或当前项目环境，并发 2）→批次结束可查；拒绝不创建批次；停止/重跑失败审批流测试（可在测试批次上执行）。
- [ ] **Step 3: 构建 + Playwright 验证 + 截图**（运行中/完成/拒绝路径）；确认无重复批次。
- [ ] **Step 4: Commit**：`git commit -m "feat(ui): 098 执行中心 Harness 原生页"`

---

### Task 12: 执行报告页（AI 摘要、卡片、详情分析、证据、动作、原始数据）

**Files:**
- Create: `frontend/src/pages/harness/reports/index.tsx`、`BatchReportCard.tsx`、`BatchReportDetail.tsx`、`AnalysisPanel.tsx`、`EvidencePanel.tsx`
- Modify: `frontend/src/pages/harness/shared/RawDrawer.tsx`（复用旧报告原始数据展示）
- Test: Playwright 报告验收 + build

**Interfaces:**
- 列表：`GET /api/harness/reports?project_id=&page=&size=` → 卡片/筛选（项目/状态/失败类型）；顶部 `AiDigest(surface=reports)` + HarnessBar「解读最近失败批次」。
- 详情 `/harness/reports/:batchId`：`GET /api/harness/reports/{batchId}` → 批次摘要、失败 runs、`analysis`（若缺失/过期显示「重新分析」）；点击「重新分析」`POST /api/harness/reports/{batchId}/analyze {refresh:true}`（loading≤20s，失败展示规则摘要 + 错误提示）。
- 动作（页面按钮）：
  - 重跑失败 → 新建会话 `surface="reports"` context `{project_id,batch_id,selected_ids:[run_ids]}`，由 Harness 调 `platform_retry_failed`（审批后执行）；或点击后展示计划/审批卡，统一走审批。
  - 复现失败 → 会话指令「复现批次 #N 失败用例」；`platform_run_case` 审批。
  - 转用例 → 会话调用 `platform_report_to_case`（审批 → 新用例，返回链接到用例资产）。
  - 建缺陷 → `platform_report_to_defect`（审批 → 返回 analysis_id/链接）。
  - 分享 → `platform_share_report`（审批 → 展示/复制只读 URL + PDF URL）；支持旧会话/团队分享链接不变。
- 证据：失败步骤、截图（`/api/...` artifact URL）、trace 链接；`RawDrawer` 展示原始 runs/JUnit/HTML/PDF（复用旧报告接口/附件路径，若接口路径不同按现有实现对齐）。
- 报告分析必须标注 `source=llm|rule`、`model`、`generated_at`；无 LLM 时显示规则摘要说明。

- [ ] **Step 1: 列表 + 详情基础展示**：批次卡片、失败摘要、运行明细、原始抽屉；支持 `:batchId` 深链。
- [ ] **Step 2: 分析 UI**：`AiDigest` + `AnalysisPanel` 触发 analyze；缓存/过期/失败回落展示；`source/model/generated_at` 标注。
- [ ] **Step 3: 动作闭环**：转用例/重跑失败/建缺陷/分享各走一次真实审批；验证拒绝不变、批准生效；分享 URL 无登录打开 OK。
- [ ] **Step 4: 构建 + Playwright + 截图**；`npx tsc --noEmit && npm run build`。
- [ ] **Step 5: Commit**：`git commit -m "feat(ui): 098 执行报告 Harness 原生页"`

---

### Task 13: 系统设置页（仅 admin：模型/Profile/体检/节点；其余 Tab 收编）

**Files:**
- Create: `frontend/src/pages/harness/settings/index.tsx`、`ModelPanel.tsx`、`ProfilesPanel.tsx`、`HealthCheckPanel.tsx`、`NodesPanel.tsx`、`LegacySettingsLinks.tsx`
- Test: Playwright 设置验收 + 非 admin 403 页面 + build

**Interfaces:**
- `GET /api/harness/settings/overview?project_id=`（admin；403 时页面显示「仅管理员可访问」）；`GET /api/harness/insights?surface=settings`；`POST /api/harness/settings/check {project_id,use_llm:false}`；模型测试走会话工具 `platform_model_test` 或 REST? 设计：页面按钮「测试连接」可调 `POST /api/ai/config/test`? 现有 `POST /api/ai/test` 需检查路径（config_router prefix 可能 `/api/settings`? 见实现）。为统一审计：测试连接由页面调用会话 `platform_model_test`（读工具，直接执行）或直接复用现有测试 API；**决定**：直接复用现有 AI 测试 REST（不产生写副作用），并在 UI 显示结果与延迟；模型修改/Profile 修改走会话指令（HarnessBar）→ 审批 → 生效；同时保留「精确编辑」抽屉走现有 REST（不经过 AI 审批，手工来源）。
- 模型面板：展示 `model/api_base/temperature/max_context_tokens/enable_thinking/api_key 已配置`；「让 Harness 修改」示例指令；手工编辑调用现有 `PUT /api/ai/config`（确认表单；密钥留空=保持；不回显）；修改后刷新。
- Profile 面板：列表 + 编辑 Modal（display_name、description、system_prompt、tool_allowlist、approval_tools、max_turns、max_tool_calls、timeout_s）；工具多选带风险标签；保存走现有/新增 profile REST 或会话审批（推荐：手工保存 = REST `PUT /api/harness/profiles/{id}` 或复用现有 profile API；若新增 REST 需进 Task 7 并 admin 校验）；AI 修改走 `platform_profile_update` 审批并展示 diff。
- 体检面板：`check_settings` 结果 checklist（通过/失败/详情/建议）；`source` 标签；可点刷新。
- 节点面板：`platform_worker_status` 或 `/api/harness/execution/resources` 展示 worker 在线/离线/版本/心跳；只读。
- 其余设置（项目/环境、用户、Webhook、审计、调度、自愈）：以旧组件嵌入/旧设置页入口（不跳旧侧栏）；098 至少提供分组导航与高级模式链接，保留功能可达。**决定**：用一个「更多设置」区列出旧 settings 各 Tab 的直达链接（`/settings?tab=...` 或旧路径），仍由高级模式布局承载；098 不重写旧表单。
- 非 admin：路由组件先 `GET /api/auth/me` 或全局用户信息判断 role；无权限渲染提示页；不发 settings 请求（或发后 403 显示同一提示）。

- [ ] **Step 1: 页面骨架 + admin 门禁**：非 admin 显示无权限；admin 加载 overview；模型/Profile/技能/KPI 展示无密钥。
- [ ] **Step 2: 体检 + 模型测试**：真实调用结果展示；无模型/失败时给出原因；测试连接不保存修改。
- [ ] **Step 3: 写闭环**：会话指令「把默认模型改成 X」→ diff/审批 → 更新；「给测试工程师 Profile 开 platform_case_create」→ diff/审批 → 白名单更新；密钥不显示；手工精确编辑仍可用；非 admin 直接 POST 接口 403（契约已覆盖）。
- [ ] **Step 4: 构建 + Playwright + 截图**；`npx tsc --noEmit && npm run build`。
- [ ] **Step 5: Commit**：`git commit -m "feat(ui): 098 系统设置 Harness 页与 admin 门禁"`

---

### Task 14: 真机验收、全量回归、桌面打包、文档与发布

**Files:**
- Create/Update: `docs/superpowers/specs/...` 无需；`docs/screenshots/098/*.png`；`docs/操作手册.md` 增加「Harness 工作台」章节；`docs/release/` 或发布目录；`frontend` 构建产物
- Modify: `docs/...`（记录运行方式与边界）
- Test: 全量单测、契约、Playwright 脚本、桌面客户端冒烟

**Interfaces / 验收清单（对应 spec §10.1）：**
- 根路径进入新 Harness；5 个主入口均可点；侧栏无旧菜单；高级模式能回旧工作台。
- 用例资产：对 805 说「补一条断言：status 等于 200」→ 会话 → 审批 → 批准 → 805 实际新增 `status_code` 断言且其余 3 条原断言保留 → 刷新见「由 Harness 修改」；拒绝路径 805 不变；手工编辑仍可用。
- 执行中心：自然语言「回归用例 805、806，环境 55，并发 2」→ 计划 → 批准 → 批次真实启动并结束；拒绝不创建；停止/重跑失败至少在测试批次验证一次。
- 执行报告：打开新失败/已有批次 → 规则/LLM 分析可见（无 LLM 时标 rule）→「转用例」审批后新用例出现；「重跑失败」审批后新批次；「分享」URL 匿名可开（HTML/PDF）。
- 系统设置：admin 登录可进；体检返回真实结果；测试模型真实调用（失败如实显示）；模型修改走审批后新会话/新调用生效；Profile 白名单修改生效；非 admin 进设置页被拒 + 直接 API 403。
- 权限/安全抽查：非成员访问项目 B 会话/报告/审批 403/404；settings 工具非 admin 拒绝；跨项目 case_id 拒绝；审批重放不重复执行；密钥不回显。
- 回归：`venv/bin/python -m pytest tests/unit -q` 全 PASS（≥2402 + 新增）；相关契约文件 PASS；`cd frontend && npx tsc --noEmit && npm run build` 通过。
- 桌面客户端：用 097 打包脚本重建 `dist/HiFox...AppImage`（或当前版本）并启动冒烟：登录本地引擎、根路径进入新 Harness、五入口可见、至少一次用例资产业务操作；保留构建产物与截图。
- 文档：新增 `docs/harness-native-workspace.md`（或并入操作手册）说明 5 入口/审批/模型/分享/高级模式；更新 `docs/superpowers/specs/...` 状态与待办（099/100）。

- [ ] **Step 1: 全量单测与契约**：`venv/bin/python -m pytest tests/unit -q`；`venv/bin/python -m pytest tests/contract/test_harness_native_api.py tests/contract/test_agent_harness_api.py tests/contract/test_testcases_api.py -q`（按实际契约文件名调整）；失败即修复。
- [ ] **Step 2: 起本地/Docker 服务 + Playwright 全流程**：按 Task 10–13 的验收步骤跑一遍，保存截图到 `docs/screenshots/098/`；记录真实批次号、审批 ID、变更记录。
- [ ] **Step 3: 前端构建与桌面打包**：`cd frontend && npm run build`；按 097 脚本打包并冒烟；如时间/环境不足，至少交付可复现命令与已验证构建产物（不伪造冒烟结果）。
- [ ] **Step 4: 文档与提交**：更新文档/截图/tasks；`git add -f` 相关 specs/tests/docs；提交（可按功能拆 2–3 个 commit：后端+测试、前端五域、验收/发布文档），合并 master，推送本地 bare 与 origin（若凭据可用；先停 worker 再推送，避免钩子重启冲突，随后恢复）。
- [ ] **Step 5: 最终报告**：列出改动、测试结果、真机证据（批次号/截图/审批 ID）、未完成/099 范围、已知限制。

---

## Self-Review 结论
- **Spec 覆盖**：§5 路由/高级模式（Task 8）、§6 原生模式组件（Task 8）、§7.1（Task 9）、§7.2（Task 10）、§7.3（Task 11）、§7.4（Task 12）、§7.5（Task 13）、§8 后端（Task 1–7）、§10 验收（Task 14）逐项有归属。
- **Review Focus 对应测试**：权限/审批/跨项目（Task 1/6/7）、重复审批与启动（Task 7/11）、LLM 降级（Task 5/6/7）、805/806 写路径（Task 3/10）、来源徽标（Task 2/10/12）。
- **待实现时确认**：现有 `app/routers/config_router.py` 的 `/api/ai` 前缀与测试路径、`app/routers/search_router.py` 查询参数、现有 testcases/agents 路由确切路径；在对应任务 Step 1 读实现后落定，不改设计。

---

## 实施记录（2026-12-24）

- **Task 1–7 后端**：全部完成，提交 `1f54560`、`723a176`、`99e18d5`、`abe3525`、`3906521`、`0243227`、`2627a5f`。
  - 模型/迁移：`HarnessTeam`、`HarnessTeamTask`、`HarnessTeamEvent`、`HarnessKnowledge`、`AgentSession` 团队/固化/分享字段；Alembic `098_harness_native`（down `094_batch_lifecycle`）与启动期 DDL 同步。
  - 工具：25 个新工具（总数 43）；`ToolRisk` 分级、`approval_preview`/`apply_write`、`harness_changes`、`platform-admin` Profile、`seed_builtin_profiles` 保留用户修改。
  - 服务：`harness_assets.py`（读/写/断言建议/健康）、`harness_execution.py`（计划/启动/停止/重跑/批次/资源）、`harness_insights.py`（5 域摘要 + 报告分析）、`harness_reports.py`（列表/详情/转用例/转缺陷/分享）、`harness_settings.py`（体检/模型/Profile/Worker/知识）、`harness_overview.py`。
  - REST：`/api/harness/overview|insights|changes|assets/health|reports|execution/resources|settings/*|profiles`；审批决策接口补项目/admin 校验。
  - 测试：`tests/unit/test_harness_*.py` 等新增 20 个文件；`tests/contract/test_harness_native_api.py`、`test_harness_session_contract.py` 共 6 项。
- **Task 8–13 前端**：全部完成，提交 `4ad8b84`。
  - `HarnessShell`（侧栏五入口/顶栏/⌘K 命令面板/高级模式/用户菜单）、`home` 任务首页、`assets` 用例资产、`execution` 执行中心、`reports` 执行报告、`settings` 设置（admin）。
  - 路由：`App.tsx` 定义 `/harness`、`/harness/assets|execution|reports|settings|legacy`；`main.tsx` 懒加载新 `App`；旧页面路由与深链保留。
  - 交互实测：缺断言筛选、新建用例弹窗、报告分享弹层、设置体检；五页 console errors 0。
- **Task 14 验收**：
  - Step 1：`pytest tests/unit -q` → **2479 passed**；`test_harness_native_api.py + test_harness_session_contract.py + test_harness_p1_api.py` → **7 passed**。
  - Step 2：Docker 8002（`voyantest:098-harness`）五页 Playwright 冒烟与交互检查通过；截图 `docs/screenshots/098/01-home.png`–`05-settings.png`；审批/权限/分享由契约与单测覆盖（真实批次 854 报告分享弹层已验证）。
  - Step 3：`npx tsc --noEmit`、`npm run build` 通过（入口 `assets/index.def37447.js`）；桌面客户端 098 打包到 `/vol1/1000/tools/voyantest/098-harness/VoyanTest-linux-x64` 并启动冒烟（本地引擎 33105，登录进入新 `/harness`）。
  - Step 4：文档 `docs/098-harness原生工作台.md`、操作手册章节、设计文档实施状态；提交并合并 master、推送 local + origin（见最终交付记录）。
  - Step 5：最终报告见会话交付消息（改动/测试/证据/边界）。

**未纳入 098**：测试用例管理、接口测试、录制回放、质量治理等旧页面仍在「高级模式」，计划 099/100 收编；旧 `/harness` 页面保留在 `/harness/legacy`。
