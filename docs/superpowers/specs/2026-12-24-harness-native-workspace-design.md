# Harness 全域化设计：把 VoyanTest 变成 Harness 原生测试产品

- 日期：2026-12-24
- 状态：待批准（A 方案已由用户选择）
- 关联：`docs/096-harness工作台.md`、`docs/097-harness-p1.md`、提交 `ce137d7`
- 范围：096/097 之后的下一阶段（暂称 098 系列）

## 1. 背景与问题

096/097 做出了 Harness 工作台：`/harness` 成为默认首页，具备测试任务、协作团队、知识库、固化回放、PDF/分享。但它目前只是**一个独立页面**：

- Harness 侧栏只有 3 个 Tab；底部的「用例资产 / 执行中心 / 执行报告 / 系统设置」是通向**旧版完整工作台**的链接。
- 那四个页面仍是传统的表格 + 表单 + 手工 CRUD，页面里没有任何 AI 参与，和 Harness 没有关系。
- Harness 的工具体系目前只有 18 个（浏览器 7 个、平台读取/执行/元素 9 个、知识库 1 个、结束 1 个）；创建/修改用例、执行计划与停止、报告分析、模型与 Agent 配置等能力都不在 Agent 手边。
- 会话上下文目前只有 `project_id` + `goal`，没有「从哪个页面、针对哪批对象发起」的概念，页面与 Agent 是割裂的。

用户结论：这不算 harness 化；需要**全部 harness 化**——把整个产品改造成 Harness 原生，而不是给旧页面加入口。

## 2. 意图、目标与边界

### 2.1 意图

VoyanTest 不再是一个「带 AI 功能的测试管理平台」，而是一个 **Harness 原生的 AI 测试工作台**：用户用目标和指令驱动测试工作；每个业务域都是 Agent 的工作现场，展示 AI 的结论、计划、证据与待审批动作；传统增删改查退到「精确编辑 / 原始数据」层。

已选方案：**A. 全域 Harness 工作台**（见 §5）。

### 2.2 目标

- G1：整个产品只有一个 Harness 壳；主入口为 5 个：**任务、用例资产、执行中心、执行报告、系统设置**。
- G2：四个业务域都成为「AI 原生页面」：上下文指令条 + AI 摘要 + AI 建议动作 + 可追问的 Harness 侧栏 + 审批 + 证据/原始数据下钻；页面不再等于旧版表格页。
- G3：Agent 能力覆盖四个域的关键写操作：用例增改、执行计划与启动/停止/重跑、报告分析/转用例/重跑、模型与 Agent 配置检查/修改；页面上的 AI 动作与对话调用同一套能力。
- G4：旧版完整工作台不再出现在主菜单；未迁移的旧功能收敛到「高级模式」，已迁移的路由跳到新页面，最终删除旧布局与旧页面。
- G5：AI 结论可追溯、写操作可审批、密钥不泄漏、跨项目不串数据；LLM 不可用时有确定性降级。

### 2.3 非目标

- 不重写执行引擎、接口测试引擎、录制引擎、数据库结构；复用现有 service/API。
- 不重做多租户/RBAC/组织模型；沿用 `user.project_ids` 与现有认证。
- 本阶段不做移动端写操作（只读分享页保留）；不做语音/多模态；不做离线。
- 不替换现有 `harness_profiles` / `agent_definitions` 的数据模型（只做配置入口与工具补齐）。
- 不承诺「一句话替代所有批量操作」：批量维护仍保留表格选择与精确编辑。

### 2.4 反目标

- 只给旧页面塞一个「问 AI」按钮，页面主体仍是旧 CRUD（= 方案 C，已否决）。
- AI 摘要/建议不是来自真实模型或确定性数据，只是写死的营销文案。
- 再出现「Harness 是壳，功能在旧页」；或旧页面仍然作为 Harness 侧栏的平级入口。
- 为了 AI 牺牲效率：批量勾选、对比、精确改值必须仍然顺手。
- 写操作无审批、无审计，或把 API Key 暴露给模型/页面日志。

## 3. 当前约束与依据

- 技术栈：FastAPI + PostgreSQL 16 + SQLAlchemy async；React 18 + Arco Design + Vite；`/harness` 为独立全屏页面，其余路由走旧 `PageLayout`（`frontend/src/main.tsx:174-177`）。
- Harness 已有：会话/团队/知识库/审批/报告/分享（`app/routers/agent_harness_router.py`、`core/agent_harness/*`、`frontend/src/pages/harness/index.tsx`）；工具定义在 `core/agent_harness/tools.py`（18 个），策略 `core/agent_harness/policy.py`，审批 `core/agent_harness/approval.py` → `core/harness/approval.py`。
- 旧工作台仍有 20+ 页面（用例、接口、录制、数据、元素、计划、执行、报告、调试、客户端、Agent、生成、对话、质量、视觉、影响域、项目、设置、Webhook、审计、我的待办、仪表盘等）。
- 当前数据规模（开发库，供验收参考）：628 条用例、34 个 Harness 会话；单测基线 2402。
- 权限：会话 Cookie + CSRF；写接口 `log_audit`；项目访问统一走 `app/services/access.py`。
- 模型：`deepseek-v4.1-flash`（`ai_configs` id=1）；Harness 已有模型重试与 `finish` 兜底（096/097）。
- 旧页面现状：`testcases`、`execution_center`、`reports`、`settings` 等仍以 `PageLayout` 表格/表单为主；页面间靠旧侧栏切换。

## 4. 方案比较（已选 A）

| 方案 | 做法 | 代价 | 结论 |
|---|---|---|---|
| **A. 全域 Harness 工作台** | 单一 Harness 壳 + 5 个 AI 原生域；旧 CRUD 退到抽屉/高级模式；工具补齐；页面与对话共享能力与审批 | 需要重做四个域的页面与一批工具；旧页面要分批收编 | **选定** |
| B. 纯对话式 | 只留一个 Harness 会话 + 对象卡片，四个域全靠工具和卡片 | 最彻底，但批量维护、浏览对比、配置项调整体验差；全部页面要消失 | 不选 |
| C. 旧页面 + AI 侧栏 | 保留旧页面，每页加「问 Harness」 | 改动最小，但视觉/交互仍是旧系统，用户已明确否决 | 不选 |

选择 A 的理由：既满足「全部 harness 化」的交互目标，又保留测试资产管理必要的浏览、排序、批量与精确编辑能力；页面用 Harness 作为主操作层，旧 CRUD 变成支撑层。

## 5. 信息架构与路由

### 5.1 主框架

```
┌─────────────────────────────────────────────────────────────────────┐
│ VoyanTest   [项目: 046-UI-verify ▾]      ⌘K 搜索 / 问 Harness   🔔待审批  ●引擎  [用户] │
├──────────────┬──────────────────────────────────────────────────────┤
│ 任务          │  页面标题 + 上下文 + AI 摘要 + Harness 指令条           │
│ 用例资产      │                                                      │
│ 执行中心      │  页面主体（AI 原生视图：卡片/列表/计划/报告/配置）        │
│ 执行报告      │                                                      │
│ 系统设置      │                                                      │
│              │                                                      │
│ 项目/引擎状态  │  右侧：Harness 侧栏（当前页面会话、审批、证据、追问）      │
└──────────────┴──────────────────────────────────────────────────────┘
```

- 主侧栏只有 5 项：**任务**（`/harness`）、**用例资产**（`/harness/assets`）、**执行中心**（`/harness/execution`）、**执行报告**（`/harness/reports`）、**系统设置**（`/harness/settings`）。
- 侧栏底部：当前项目、引擎状态、用户；不再放旧页面链接（除「高级模式」入口，见 §7）。
- 顶栏：项目切换、命令面板（`⌘K`，搜索对象 / 跳转 / 对当前页发起 Harness 指令）、待审批角标、运行中任务角标、通知、用户。
- 旧版完整工作台入口收敛到用户菜单里的「高级模式（旧版工作台）」，默认不出现。

### 5.2 旧页面 → 新归属

| 旧页面/路由 | 新归属 | 阶段 |
|---|---|---|
| `dashboard` | 任务首页概览 | 098 |
| `harness`（3 Tab） | 任务（测试任务 / 协作任务 / 知识库） | 098 |
| `testcases/functional`、`ui`、`suites` | 用例资产 > 用例（功能 / UI / 套件） | 098 |
| `api_test/*` | 用例资产 > 接口（定义 / 用例 / 场景 / 概览） | 099 |
| `recordings` | 用例资产 > 录制 | 099 |
| `test_data` | 用例资产 > 测试数据 | 099 |
| `elements` | 用例资产 > 元素库 | 099 |
| `plans`、`my_tasks` | 执行中心 > 计划与轮次；任务首页「待我处理」 | 099 |
| `execution_center` | 执行中心 > 运行 | 098 |
| `reports` | 执行报告 > 批次报告 | 098 |
| `quality`、`visual`、`impact` | 执行报告 > 质量；用例资产 > 视觉基线；执行中心 > 影响域运行 | 099 |
| `debugger`、`run-debug` | 执行中心 > 单次调试 / 报告明细 | 099 |
| `agents`、`agent-runs`、`agent-run-detail` | 系统设置 > 执行节点；执行中心 > Agent 运行记录 | 099 |
| `agent_workspace`、`chat` | 收编进任务（Harness 会话）；旧会话仅高级模式可查 | 099/100 |
| `gen`、`gen-history`、`ui_pages` | 用例资产 > 生成 / UI 页面；生成历史进抽屉 | 099 |
| `projects` | 系统设置 > 项目与环境 | 098（只读归属）/099 |
| `settings` | 系统设置（全部 Tab 重组） | 098 核心、099 其余 |
| `agent_definitions` | 系统设置 > Agent 配置（与 Harness Profiles 统一入口） | 098/099 |
| `webhooks`、`audit-logs` | 系统设置 > 集成；系统设置 > 审计 | 099 |
| `setup`、`login`、`change-password`、只读分享页 | 保留 | — |

> 表中「098」为本轮范围；「099」在下一迭代按同一模式收编，保证最终**所有**旧页面都在 Harness 域内。

### 5.3 高级模式与旧路由策略

- 098：旧页面从主菜单消失；通过用户菜单「高级模式」或旧 URL 仍可访问（带顶部细横幅「旧版工作台 · 返回 Harness」）。这是迁移期兜底，不是主入口。
- 每个域完成迁移后，其旧路由改为跳转到对应 Harness 视图；新页面不再链接旧页（仅在「原始数据」抽屉内复用/查看）。
- 099 完成剩余域收编；100 移除旧 `PageLayout` 导航与不再需要的旧页面，`/`、`/harness/*` 成为唯一入口。
- 旧 URL 至少保留重定向一年（收藏/外部链接兼容），重定向由前端路由表集中维护。

## 6. 通用 Harness 原生页面模式

所有域页面由一套可复用组件构成，保证「一眼是 Harness」而不是各写各的。

### 6.1 组件与页面骨架

| 组件 | 职责 |
|---|---|
| `HarnessShell` | 侧栏、顶栏、项目切换、命令面板、审批/运行角标 |
| `SurfaceHeader` | 页面标题、上下文（项目/筛选/计数）、刷新时间 |
| `AiDigest` | 当前域的 AI 摘要卡（结论 + 指标 + 建议动作）；标注来源/模型/生成时间；缓存 |
| `HarnessBar` | 页面级指令条：输入目标或点建议 chip；提交后打开/续接右侧 Harness 会话 |
| `ActionChips` | 来自摘要、选中项或固定场景的建议动作（如「补断言」「重试失败」） |
| `HarnessPanel` | 右侧会话抽屉：消息/工具时间线/审批/产物/追问；可展开为 `/harness` 任务详情 |
| `ApprovalSheet` | 写操作审批：动作、参数、影响对象、diff/预览、批准/拒绝/备注；复用现有审批流 |
| `EvidenceDrawer` | 证据：截图、trace、报告、失败步骤 |
| `RawDrawer` | 原始数据与精确编辑表单（旧 CRUD 的落点） |
| `ProvenanceBadge` | 「由 Harness 修改 · 会话/时间」或「手工编辑」 |
| `CommandPalette` | `⌘K`：跳转页面、搜索用例/批次/报告、对当前上下文发起指令 |

### 6.2 页面交互闭环

1. **发起**：在页面顶部 HarnessBar 输入目标，或点击建议/选中项动作。前端调用 `POST /api/agent/sessions`，带 `surface`（如 `assets`）与 `context`（`project_id`、`selected_ids`、`filters`、`tab`），并立即在右侧 `HarnessPanel` 打开。
2. **执行**：会话由现有 `AgentLoop` 运行；系统提示注入「当前页面 + 对象上下文 + 动作约定」；工具调用按策略读/审批/写。
3. **审批**：写操作在 `ApprovalSheet` 展示参数与目标对象（diff/预览）；批准后执行；拒绝则模型收到拒绝结果并终止/改方案。
4. **回写**：工具完成写操作后记录 `harness_changes` 与 `audit_logs`；前端在会话结束、审批完成或手动刷新时重取页面数据；受影响对象显示 `ProvenanceBadge`。
5. **沉淀**：会话、工具调用、报告/截图作为 artifacts 保留；可固化为用例/知识（097 已有能力）。
6. **降级**：模型不可用/超时 → 页面 digest 回落规则摘要、指令条提示「AI 不可用，可手工操作/重试」；不影响普通 CRUD。

### 6.3 AI 摘要（Digest）

- 内容：确定性指标（来自 DB）+ 最多 2–3 条 LLM 结论/建议；结构化返回 `{summary, highlights[], actions[], source: llm|rule, model, generated_at}`。
- 生成：`app/services/harness_insights.py`，LLM 超时 20s、失败即返回规则摘要；按 `(project_id, surface, entity_id)` 缓存 5 分钟（`harness_insights` 表）；页面 `GET /api/harness/insights?surface=...` 读取，`?refresh=1` 强制刷新。
- 页面必须清晰标注「AI 摘要」/「规则摘要」及生成时间；不伪造 AI。
- 无需 LLM 的纯统计（计数、状态）永远由后端直接返回。

### 6.4 写操作与审批

- **风险与默认策略**：每个工具在 `core/agent_harness/tools.py` 旁的 `TOOL_RISKS` 映射里标注 `read / write / destructive`；`evaluate_policy(profile, tool_name)`：不在白名单 → `deny`；`risk != read` → `approval`；`approval_tools` 命中 → `approval`；其余 `allow`。098 **不引入** `auto_approve_tools`（后续版本再开放）；现有 `approval_tools` 继续生效，且不能把 write/destructive 工具降级为免审批。
- **审批即草稿**：不新增草稿表。页面 AI 动作产生的待确认写操作就是一条 `agent_approvals`（或旧审批文件）记录：包含工具名、参数、影响对象摘要、预览/diff、目标项目；审批通过后由工具执行器落库并写 `harness_changes` + `audit_logs`；拒绝则不执行、不写 `harness_changes`，模型收到拒绝结果。用户要改内容 → 拒绝并补充要求，或点「手工编辑」在 RawDrawer 改（手工保存不走 AI 审批，沿用现有确认弹窗）。
- **审批展示**：`ApprovalSheet` 在右侧面板内渲染；写操作展示字段级差异（更新）、完整新对象（创建）、影响范围/删除数量（删除/停止/重跑）；密钥字段只显示「将设置新值 / 保持不变」，永不回显。等待中的审批在顶栏角标可见，刷新页面仍可处理。
- **变更记录**：`harness_changes` 记录已生效的 AI 写操作（`project_id`、`entity_type`、`entity_id`、`action`、`session_id`、`summary`、`before`/`after` 摘要、`created_at`）；页面用 `GET /api/harness/changes?entity_type=&entity_id=` 展示「由 Harness 修改 · 会话/时间」来源徽标；`audit_logs` 同步记 `harness.<action>` + `session_id`。手工编辑显示「手工」或旧审计来源。
- **不撤销**：删除不可恢复（必须在审批中展示目标摘要）；更新类审批展示 diff；本阶段不做一键撤销。

### 6.5 上下文与权限

- **会话字段**：`harness_sessions` 新增 `surface VARCHAR(32) NULL`、`context JSON NULL`；`surface ∈ {tasks, assets, execution, reports, settings}`；`context` 在**创建会话时固化**（不随后续消息变化；同一页面会话中用户可继续用自然语言指定其他对象，但不自动改 context 对象清单）。新建会话时若 `surface` 为空则按旧行为视为 `tasks`。
- **绑定项目**：除 `tasks` 外，`assets/execution/reports` 必须带 `project_id` 且用户有权限（非 admin 需在 `user.project_ids`）；`settings` 会话仅 admin 可创建，可带当前项目也可全局（`project_id` 为空）；`tasks` 保持现有 `project_id` 可选语义。`POST /api/agent/sessions` 对 `context` 做白名单（只允许 `surface`、`project_id`、`tab`、`filters`、`selected_ids`、`source`）与大小校验（≤8KB）；`project_id` 必须与会话项目一致，否则 422。
- **注入**：`ContextBuilder` 在系统提示前注入「当前页面上下文」块（页面名、当前项目、筛选、选中对象 ID + 名称 + 关键状态，最多约 1.5k 字符）；对象摘要由后端按白名单查询生成，不把任意用户文本拼入系统提示。
- **越权防线**：会话受用户 `project_ids` 约束；工具执行前再次校验当前会话/用户对目标项目的访问权；跨项目对象 ID 一律拒绝；`settings` 全局写工具额外要求 `role=admin`（双保险：策略 + 执行器）；`/api/harness/changes`、审批决策、会话详情均按项目权限过滤。
- **审批人规则**：审批是「确认 Agent 替你执行的动作」，不是同行评审。允许会话创建者审批自己的会话（单用户也必须可用）；同一项目内其他有权限用户也可审批（共享工作区场景），拒绝跨项目/无权限用户；`settings`/全局配置类审批仅 admin 可决定。审批决策接口在现有「可访问会话」检查上补充：目标项目权限 + 全局动作 admin 校验；不引入新角色。
- **页面会话可见性**：页面会话与任务会话同表同模型；在「任务」列表可见并带来源标记（如「用例资产」）；从任务详情可回到来源页面；删除来源对象不影响会话/审计留存（对象名做快照）。

## 7. 各域设计

### 7.1 任务（首页 + 会话/团队/知识库）

**定位**：所有工作的起点和运行中心；对应旧 `dashboard` + `harness` + `agent_workspace`/`chat` 的职责。

```
任务
┌──────────────────────────────────────────────────────────┐
│ 把测试目标交给 Harness…                                    │
│ [例: 回归登录流程, 补 3 条异常用例, 解读昨天失败批次]        │
│ 项目 046-UI-verify  画像 测试工程师   [开始]               │
├──────────────────────────────────────────────────────────┤
│ 建议任务: 登录流程回归 · 补异常用例 · 解读失败报告 · 配置体检  │
├──────────────────────────────────────────────────────────┤
│ 待我处理: [审批 2] [失败报告 1] [待办 3]                     │
│ 进行中: 协作团队 v4 … / 用例生成 …                           │
│ 最近任务 / 最近报告 / 资产健康（缺口/不稳定/缺断言）           │
└──────────────────────────────────────────────────────────┘
```

- 保留现有三 Tab：测试任务 / 协作任务 / 知识库；任务详情、时间线、审批、报告、分享、固化回放全部保留。**096/097 已交付的 P1 能力不删不降级**：协作团队（规划/派发/审阅/团队报告/分享/PDF）、知识库（自动采集 + 检索 + 手动新增）、会话固化回放（`/api/harness/sessions/{id}/solidify`、`/replay`）、会话报告/分享/审批、`/api/harness/teams/*`、`/api/harness/share/*` 保持原 API 与入口（迁移到 `home/` 后保留 `?session=`/`?team=` 深链或重定向；`/harness` 继续是任务首页）。
- 新增：首页总览（`GET /api/harness/overview`：待审批、排队/运行中、最近报告、资产健康摘要、待办）；任务列表 `surface` 来源标签；「从页面发起」的任务可跳回来源页面。
- 对话工作台（旧 `/chat`）不再保留独立页面；旧记录在高级模式可查，新对话统一走 Harness 任务。
- 验收任务示例：
  - 「给 046 项目补 3 条登录异常用例，覆盖空值、错误密码、锁定」→ 生成草稿 → 审批 → 落库。
  - 「审查用例 805 的断言是否充分」→ 读取 → 建议（不落库，除非用户点采纳/审批）。

### 7.2 用例资产

**定位**：Harness 照看的测试资产库，而不是手工表格；对应旧 `testcases`、`api_test`、`recordings`、`test_data`、`elements`。

```
用例资产
┌──────────────────────────────────────────────────────────────┐
│ 用例资产   [功能用例] [UI 用例] [套件] [接口] [录制] [数据] [元素] │
│ AI 摘要: 628 条 · 42 条缺断言 · 7 条近 7 天不稳定 · 3 条无元素关联 │
│ 建议: [给失败用例补断言] [查重复] [清理失效元素] [从接口文档生成]   │
│ [让 Harness 补用例 / 改定位器 / 批量整理……]        [🔍 搜索]    │
├──────────────────────────────────────────────────────────────┤
│ [ ] 名称       类型  步骤/断言  最近执行      质量信号      操作   │
│ [ ] 登录-空值   UI    4/0      3 天前失败    缺断言 不稳定   ⋯    │
│ [ ] 登录-成功   UI    5/2      昨天通过      稳定           ⋯    │
│  ⋯ 行内: 运行 · 问 Harness · 编辑（抽屉）                        │
└──────────────────────────────────────────────────────────────┘
  选中 3 条 → [让 Harness 处理 ▾] 补断言 / 改定位器 / 转 API 用例 / 加入计划
```

- **AI 摘要**：数量、缺断言、近 7 天失败/不稳定、元素关联缺失、重复候选；LLM 给出 1–2 条建议。
- **默认新建**：主按钮「让 Harness 新建」→ 输入目标（或选接口/页面/录制来源）→ Harness 生成草稿（步骤、断言、定位器）→ 预览 diff → 审批保存；次按钮「手工新建」保留原表单（抽屉）。
- **编辑**：表格行内只放状态/负责人等轻量字段；步骤/断言/元素在抽屉；抽屉内提供「让 Harness 改这条」。
- **批量**：选中后动作走 Harness（生成会话，带选中 ID）；批量执行可直接生成执行计划（跳执行中心确认）。
- **质量信号**：缺断言/不稳定/最近失败来自确定性统计；由后端计算，不靠 LLM。
- **元素库**：展示元素主定位/候选链/被引用次数；AI 动作「修复失效定位」（写需审批）、「清理未使用元素」（破坏性，审批）。
- **接口/录制/数据/UI 页面/生成**（099）：同一壳内分 Tab 或子页；生成动作成为「让 Harness 生成接口用例/从录制生成用例/从页面生成用例」；生成历史作为会话/来源徽标，不再独立菜单。
- 旧页面完整能力（导出/导入 xlsx、套件、模块、搜索等）在 098 保留：以新用例 Tab 复用现有组件/接口为主，UI 外壳与上方 AI 层重做（不是 iframe 旧页）。
- 工具（098）：`platform_case_create`、`platform_case_update`、`platform_case_delete`、`platform_case_health`；保留 `platform_list_cases/get_case/run_case`；`platform_list_elements/update_element/heal_element` 保留；`platform_suggest_case_assertions`（确定性建议 + 规则，不调 LLM，或由 Agent 自行分析）。
- 场景验收：
  - 「把用例 805 的断言补一条：status 等于 200」→ 读用例 → 草稿/diff → 审批 → 落库 → 行显示来源。
  - 「查一下 046 里最近失败的 UI 用例，各补一条断言」→ 列用例 → 草稿 → 批量审批 → 落库。

### 7.3 执行中心

**定位**：Harness 驱动的测试执行；人类表达目标，Harness 负责选用例、环境、并发与重试；对应旧 `execution_center`、`plans`、`debugger`、`agents/agent-runs`（部分）。

```
执行中心
┌──────────────────────────────────────────────────────────────┐
│ 运行中 1 · 排队 0 · 待审批 0        Worker 2 · 浏览器 3（系统状态）│
│ Harness: 回归登录和支付流程，Chrome，失败先重试环境问题……  [规划]   │
├──────────────────────────────────────────────────────────────┤
│ 执行计划（由 Harness 生成，待确认）                              │
│  用例 4 条 · 环境 55 本地 · 并发 2 · 失败自动重试 env            │
│  [确认执行] [调整] [取消]            ← 审批动作 execution_start  │
├──────────────────────────────────────────────────────────────┤
│ 正在执行                                                       │
│  ● 批次 #860 运行中 2/4  [查看现场] [停止]                      │
│    登录-空值 运行中 · 登录-成功 通过 …                          │
│ 最近执行                                                       │
│  #859 全部通过 · 5 用例 · 12s  [报告] [让 Harness 解读]          │
└──────────────────────────────────────────────────────────────┘
```

- **执行计划（不单独落库）**：098 不新增执行计划表；计划是 `platform_execution_plan`/页面选择生成的结构化预览对象 `{case_ids, environment_id, browser, concurrency, shard_agents, shard_count, agent_names, dataset_*, session_reuse, stop_on_error}`，同时携带依据与风险提示。无论来自 Harness 还是手工勾选，都先展示同一张「计划卡」（用例列表、环境、浏览器/并发/分片、重试策略、预计耗时），确认后才调用现有 `POST /api/testcases/batch-run` 启动；启动后只落 batch/run 与现有字段（`parallelism`、`shard_count`、`shard_plan` 等）。手动用户点「确认执行」= 计划卡二次确认（UI confirm，不需 Agent 审批）；Harness 调 `platform_execution_start` = 写工具，走审批。`platform_execution_plan` 缺省从会话 `context.selected_ids` 取用例，也可由模型显式传参；不产生批次、不写库。
- **自然语言规划**：`platform_execution_plan` 工具根据项目用例、历史失败、环境、用户约束生成计划（返回结构化 plan，含依据与风险）；`platform_execution_start` 校验 plan 后启动（写 + 审批）。
- **手工路径**：用例资产勾选 →「执行」→ 预填计划卡；「高级执行」保留旧批跑参数表单（抽屉），同样生成计划/确认。
- **运行现场**：批次卡片显示进度、失败分类、失败原因摘要；点开显示子任务/工具时间线（若为 Harness 执行）或旧报告明细；支持「停止」（审批/确认）、「重试失败」（`platform_retry_failed`，需审批；仅 env 自动重试仍按 049 规则）。
- **资源状态**：Worker 数、在线客户端、浏览器池/队列移到页面顶部右侧的紧凑状态条（点击展开），不占主视觉。
- **测试计划与轮次**（099）：旧 050 的计划/轮次收进「计划」子 Tab，展示为可复用执行配方；AI 动作「按计划跑一轮」「把失败用例生成新轮次」。
- **调试**（099）：单次运行/调试作为「调试」子页，保留旧调试器能力，入口不占主菜单。
- **执行节点/Agent 运行**：节点与客户端状态在系统设置；Agent 运行记录在执行中心「Agent 运行」抽屉（099）。
- 工具（098）：`platform_execution_plan`、`platform_execution_start`、`platform_execution_stop`、`platform_retry_failed`、`platform_list_batches`、`platform_resource_status`；保留 `platform_batch_status`、`platform_run_case`、`platform_list_environments`。
- 场景验收：「回归 046 的登录流程用例（805、806），环境 55，并发 2」→ 计划 → 审批 → 批次运行 → 结束后生成/链接报告；「停掉 #860」→ 确认 → stopped；「重跑 #860 的失败」→ 审批 → 新批次。

### 7.4 执行报告

**定位**：从「批次列表」升级为 AI 质量分析：结论、根因、证据、下一步；对应旧 `reports`（以及 099 的 `quality`/`visual`/`impact`）。

```
执行报告
┌──────────────────────────────────────────────────────────────┐
│ AI 摘要: 近 24h 3 批次 · 5 真实缺陷 · 2 环境问题 · 最不稳定: 登录  │
│ 建议: [让 Harness 复现失败] [建缺陷] [转用例] [分享]             │
│ 筛选: 项目 / 批次 / 失败类型 / 时间                             │
├────────────────────────────┬─────────────────────────────────┤
│ 批次卡片                    │ 选中批次 #859 的 AI 分析           │
│ #859 登录回归 2 失败 1 通过  │ 结论: 1 个真实缺陷(断言) + 1 环境   │
│  真实缺陷 1 · 环境 1        │ 根因: 环境 55 服务未启动；登录成功   │
│ [解读] [复现] [重跑失败]     │ 断言期望 200 实际 500 …           │
│ #858 全部通过 1/1           │ 证据: 截图 · trace · 失败步骤      │
│                            │ 动作: [让 Harness 复现] [转用例]   │
│                            │       [建缺陷] [分享] [重跑失败]    │
│                            │ 原始数据 ▸（运行/日志/旧报告）       │
└────────────────────────────┴─────────────────────────────────┘
```

- **AI 摘要**：按项目聚合最近报告 -> 结论 + 风险 + 建议；LLM 生成，缓存；规则兜底。
- **批次分析生成方式**：`GET /api/harness/reports/{batch_id}` 只返回现有批次数据 + 缓存分析（`harness_insights`，`surface='reports'`、`kind='batch_analysis'`，TTL 30 分钟；过期返回 `analysis_stale=true`）；不阻塞在 LLM 上。首次打开或点「重新分析」时，前端调用 `POST /api/harness/reports/{batch_id}/analyze`（同步、≤20s，带当前用户权限校验；失败回落规则摘要并返回 `error`）；`platform_report_analyze` 工具复用同一函数。098 不引入后台分析 worker。
- **报告列表**：卡片展示批次、结论标签（真实缺陷/环境/数据/断言/不稳定/通过）、失败类型计数、AI 摘要一行；筛选与搜索保留。
- **报告详情**（`/harness/reports/:batchId` 或在页内右侧）：
  - AI 分析：`platform_report_analyze`（读；生成/读取缓存 `batch_analysis`），输入批次 failure_summary + runs 摘要 + 失败步骤/证据；输出 `verdict`、逐失败根因、置信度、建议动作；不编造证据，引用 run_id/artifact。
  - 证据：截图/失败步骤/trace 直接展示；旧报告/HTML/PDF/分享保留。
  - 动作：复现（对失败用例发起 Harness 任务；需读取用例 + 环境）；重跑失败（审批）；转用例（将失败场景生成新用例草稿 → 审批）；建缺陷（写入现有缺陷/质量模块或生成缺陷草稿 → 审批）；分享（生成只读链接）；写入知识。
  - 原始数据抽屉：原有 runs 表、日志、JUnit、HTML、PDF；保留现有导出。
- **质量/视觉/影响域**（099）：在同域下以「质量趋势」「视觉基线」「影响域」子 Tab 呈现；AI 摘要跨这些数据；不新增主菜单。
- 工具（098）：`platform_list_reports`、`platform_report_detail`、`platform_report_analyze`、`platform_report_to_case`、`platform_report_to_defect`、`platform_share_report`；复用 `platform_retry_failed`、`platform_batch_status`。
- 场景验收：「解读 #859」→ AI 分析含失败分类、根因、证据；「把 #859 的失败场景转成用例」→ 草稿 → 审批 → 新用例；「重跑 #859 失败用例」→ 审批 → 新批次。

### 7.5 系统设置

**定位**：AI 控制面（模型、Agent、工具、审批、项目、节点、用户、集成），不是表单堆；对应旧 `settings`、`projects`、`agent_definitions`、`webhooks`、`agents`（部分）、`audit-logs`。**权限**：098 系统设置页仅 admin 可进入（模型/Profile/工具/节点/审计等现有配置接口多已 `require_admin`；`/harness/settings` 对非 admin 显示无权限提示，服务端接口同样校验）；普通用户的密码/偏好留在头像菜单；098 的 settings 页面会话强制 `platform-admin` + admin。

```
系统设置
┌──────────────────────────────────────────────────────────────┐
│ [模型与 AI] [Agent 配置] [工具与 MCP] [项目与环境] [执行节点] …    │
│ 配置体检: 模型连接 ✓ · 3 个 Profile 正常 · 2 个 Worker 在线        │
│ 建议: [测试模型连接] [检查工具授权] [让 Harness 调整默认模型…]     │
├──────────────────────────────────────────────────────────────┤
│ 模型与 AI                                                     │
│ 当前模型: deepseek-v4.1-flash  https://opencode.ai/zen/go/v1   │
│ 上下文 131072 · 温度 0.6 · 密钥 已配置(不显示)                  │
│ [让 Harness 修改] [精确编辑] [测试连接]                          │
│ 变更记录 / 审批…                                               │
└──────────────────────────────────────────────────────────────┘
```

- 设置分组（按旧 Tab 重组，不丢功能）：
  - **模型与 AI**：编辑现有 `ai_configs` 单行（`model`、`api_base`、`temperature`、`max_context_tokens`、`enable_thinking`、`api_key`；密钥只写）；复用 `POST /api/ai/test` 做连接测试；提示词管理沿用现有接口/页面；AI 摘要/体检。
  - **Agent 配置**：Harness Profiles（角色、系统提示词、工具白名单、审批工具、max_turns/max_tool_calls/timeout_s）、旧 Agent 定义（generation/execution/recording）统一入口；098 增加 Profile 编辑（无新建/删除；`platform_profile_update` 修改现有字段，审批 + admin；内置 Profile 仍可改，但需调整种子逻辑，见 §8.3）；可「让 Harness 帮我改 Profile」→ diff → 审批。
  - **工具与 MCP**：工具目录（名称/风险/是否需审批/被哪些 Profile 使用）、MCP 服务状态与测试（只读/测试；修改工具授权需审批）。
  - **项目与环境**：项目、环境、数据池/虚拟服务入口（旧 projects/test_data 收编）；项目切换与成员权限保留。
  - **执行节点**：客户端/Agent 节点、Worker 状态、版本与升级（旧 agents）；只读为主，升级动作需审批。
  - **用户与安全**：用户管理、登录/密码策略、CI 令牌、Webhook/通知；保留现有表单。
  - **调度与自愈**：定时任务、自动重试/自愈配置、项目记忆（旧 settings 其余 Tab）。
  - **审计**：Harness 动作与旧审计统一，能按 session 过滤。
- **AI 配置体检**：`platform_settings_check` 确定性检查（模型配置完整性、连接测试、Profile 工具引用、MCP 连接、Worker 在线、审批策略缺口）+ 可选 LLM 解读；结果以 checklist 展示。
- **让 Harness 修改配置**：必须走 `platform_settings_update_ai` / `platform_profile_update` 等写工具 → 审批 sheet 展示变更 diff（密钥只显示「将设置/不变」，不回显）；批准后更新并审计；密钥只写不读。
- **精确编辑**：保留表单（抽屉/内联），不经过 AI，不要求 AI 审批；保存写审计。
- 工具（098）：`platform_settings_overview`、`platform_settings_check`、`platform_settings_update_ai`、`platform_profile_list`、`platform_profile_update`、`platform_model_test`、`platform_worker_status`；保留/扩展只读工具；其他设置域的写工具在 099 补齐。
- 场景验收：「检查当前模型配置并测试连接」→ checklist（配置完整、连接成功/失败原因）；「把默认模型改成 X」→ diff → 审批 → 更新 → 重启/热生效说明；「给测试工程师 Profile 开 platform_case_create 工具」→ diff → 审批 → 更新。

## 8. 后端设计

### 8.1 数据与迁移（幂等 DDL + Alembic）

- `harness_sessions` 新增：`surface VARCHAR(32) NULL`、`context JSON NULL`；索引 `(project_id, surface, created_at)`。
- 新表 `harness_insights`：`id`、`project_id`、`surface`、`entity_id VARCHAR(64) DEFAULT ''`、`kind VARCHAR(32)`、`content JSON`、`source VARCHAR(16)`、`model VARCHAR(128)`、`generated_at`、`expires_at`；唯一 `(project_id, surface, entity_id, kind)`。
- 新表 `harness_changes`：`id`、`project_id`、`entity_type`、`entity_id`、`action`、`session_id`、`summary`、`before JSON`、`after JSON`、`created_at`；索引 `(entity_type, entity_id, created_at)`、`(project_id, created_at)`。
- 迁移：Alembic 版本 `098_harness_native`，`down_revision = "094_batch_lifecycle"`（当前仓库最新 Alembic；096/097 的表/列为启动期 `app/bootstrap/ddl.py` 幂等 DDL，不回填为 Alembic 版本，避免伪造不存在的 097 基线）；098 的新表/新列同时加入启动期幂等 DDL，`schema_guard` 同步；生产升级 = 备份 → `alembic upgrade head`（或启动期自动 DDL）→ 校验。

> 不单独建 `batch_analysis` 表：批次分析保存为 `harness_insights(surface='reports', entity_id=batch_id, kind='batch_analysis')`；页面 digest 用同一表。

### 8.2 会话上下文

- `CreateSessionRequest` 加 `surface`、`context`；`surface ∈ {tasks, assets, execution, reports, settings}`；校验 context 白名单/大小（≤8KB）、`project_id` 与会话一致；`context` 创建时固化、只保存白名单 JSON，注入提示时由 `ContextBuilder` 生成受控摘要（对象清单后端查库生成，最多 20 条）；`settings` surface 仅 admin 且默认 profile=`platform-admin`、可用全局 `project_id=None`。
- `ContextBuilder` 增加 `page_context` 块：页面、项目、筛选、选中对象清单（后端查 DB 生成名称/状态，最多 20 条）；明确「页面上下文只是起点，仍可请求项目内其他对象」。
- 会话列表/详情返回 `surface`、`context`；`/api/harness/overview` 聚合当前项目待审批/运行中/报告/资产健康/待办。
- 页面会话与任务会话同一模型；不做另一套 Agent。

### 8.3 工具族与策略

- 保留现有 18 个工具名与语义（profile 白名单兼容）；新增工具采用 `platform_*` 命名，按域分组。
- 工具风险元数据：源文件 `core/agent_harness/tools.py` 旁新增 `TOOL_RISKS: dict[str, str]`（`read/write/destructive`，未声明默认 `read`）；修改 `core/agent_harness/policy.py::evaluate_policy`：白名单 deny → `risk != read` 或 `approval_tools` 命中 → `approval` → 其余 allow。**098 不增加 `auto_approve_tools` 字段/UI**；`approval_tools` 保留且无法把 write/destructive 降级。
- Profile 权限与种子：`harness_profiles` 现有列不变；`seed_builtin_profiles` 改为「仅新建时写入默认值；已有内置 Profile 仅在未被修改过时（`updated_at == created_at`）同步代码默认值，用户改过后保留」；098 给内置 Profile 的默认 `tool_allowlist` 增补新工具（测试工程师获得用例/执行/报告/设置只读工具；ui-executor/ui-healer 保持执行与元素工具，并补 `platform_list_reports`/`platform_report_analyze` 只读；新增内置 `platform-admin` 仅 admin 可用，含设置写工具 + `platform_profile_list`/`platform_settings_*`/`platform_model_test`）。`POST /api/agent/sessions` 当 `surface=settings` 时强制 `profile=platform-admin` 且 `user.role=admin`，否则 403；全局写工具在执行器二次校验 admin。内置 Profile 不被覆盖后，代码默认值升级由体检提示（可选手工同步）。
- 写工具调用共享 service（与 REST 相同），不复制业务逻辑；每个写工具在审批通过后执行并返回结构化结果 + 变更摘要。
- 工具清单（098）：

| 域 | 工具 | 风险 |
|---|---|---|
| 用例 | `platform_case_create`、`platform_case_update`、`platform_case_delete` | write/write/destructive |
| 用例 | `platform_case_health`、`platform_suggest_case_assertions` | read |
| 执行 | `platform_execution_plan` | read |
| 执行 | `platform_execution_start`、`platform_execution_stop`、`platform_retry_failed` | write/destructive/write |
| 执行 | `platform_list_batches`、`platform_resource_status` | read |
| 报告 | `platform_list_reports`、`platform_report_detail`、`platform_report_analyze` | read |
| 报告 | `platform_report_to_case`、`platform_report_to_defect`、`platform_share_report` | write/write/write |
| 设置 | `platform_settings_overview`、`platform_settings_check`、`platform_profile_list`、`platform_model_test`、`platform_worker_status` | read |
| 设置 | `platform_settings_update_ai`、`platform_profile_update` | write |
| 知识 | `knowledge_search`（已有）、`knowledge_add` | read/write |

- 工具执行器按域拆分文件（`tools_cases.py`、`tools_execution.py`、`tools_reports.py`、`tools_settings.py`），`ToolRegistry` 组装；`tools_for_profile` 仍按白名单。
- 报告「转缺陷」复用现有质量缺陷报告：`app/services/quality_defect.py::create_defect_report` → `POST /api/quality/defect-reports`，落 `api_ai_analyses(kind='defect')`（标题、markdown、字段、证据文件、脱敏）。`platform_report_to_defect` 以 `run_id`（或整批代表失败 run）调用同一 service，审批通过后创建并返回 `analysis_id`、标题、markdown 摘要、证据下载链接；不新建缺陷体系。
- 执行计划：`platform_execution_plan` 从参数/上下文解析 case_ids、environment_id、并发、分片、重试；`platform_execution_start` 必须带 plan 摘要（或显式参数）并校验；启动后复用现有批次执行服务与生命周期。计划只存在于当前会话/页面（消息上下文 + 审批参数），不单独持久化；已启动批次的参数在报告中展示。`platform_execution_stop` 对运行中批次调用现有 stop 服务，标记 destructive 并审批。
- 模型配置更新：映射现有 `ai_configs` 单行（id=1）字段：`model`、`api_base`、`temperature`、`max_context_tokens`、`enable_thinking`、`api_key`；只更新这一全局行，per-agent `llm_config` 保持只读展示；`api_key` 只接受新值，缺省或 `***` 表示保持不变，拒绝空串（不支持清空）；更新后调用 `app/agent_resolver.py::invalidate_agent_cache()`，新会话/新 LLM 调用生效，无需重启进程，运行中的会话不回溯。密钥不写入会话/日志/审批描述（用 `***`）。

### 8.4 页面 AI 服务

- `app/services/harness_insights.py`：`get_digest(project_id, surface, *, refresh=False)`（读缓存；refresh 才同步调 LLM，≤20s，失败回落规则摘要并标 `source=rule`）、`analyse_batch(batch_id, *, refresh=False)`（同步 LLM，缓存 30 分钟；失败回落规则摘要）、`check_settings(project_id)`（确定性检查 + 可选 LLM 解读）；`source/model/generated_at` 必填。页面 digest 缓存 5 分钟；GET 不调 LLM。
- `app/services/harness_changes.py`：`record_change(...)`、`list_changes(...)`；写工具/部分页面 AI 动作调用；审计统一 `log_audit`。
- `app/services/harness_actions.py`（可选）：页面按钮触发的确定性动作（如「测试连接」「重试失败」）复用 service；AI 动作统一进会话。

### 8.5 API 汇总（新增/调整）

- `GET /api/harness/overview`：首页聚合。
- `GET /api/harness/insights?surface=&entity_id=&refresh=`：页面/批次摘要。
- `GET /api/harness/changes?entity_type=&entity_id=`：来源徽标/变更记录。
- `POST /api/agent/sessions`：新增 `surface`、`context`；`GET /api/agent/sessions`、`GET /api/agent/sessions/{id}` 返回。
- 报告相关：`GET /api/harness/reports`（列表，复用批次数据 + AI 结论）、`GET /api/harness/reports/{batch_id}`（详情/分析）、`POST /api/harness/reports/{batch_id}/analyze`（生成/刷新，LLM）；动作走工具或在工具外提供 REST（审批由工具层统一；页面按钮生成会话/计划，不绕过审批）。
- 设置：`GET /api/harness/settings/overview`、`POST /api/harness/settings/check`；写操作走工具会话（审批）。
- 用例/执行：沿用现有 REST；AI 操作走会话/工具；页面列表/筛选复用现有 API。
- 所有新接口沿用项目权限、CSRF、错误码约定；`/api/harness/share/*` 保持公开只读。

## 9. 前端设计

### 9.1 代码结构

```
frontend/src/pages/harness/
├── shell/            HarnessShell.tsx、Sidebar、Topbar、CommandPalette、ApprovalBadge
├── home/             任务首页、任务/团队/知识库面板（迁移现有 index.tsx 内容）
├── assets/           用例资产（Tabs、AI 摘要、表格、抽屉、批量动作）
├── execution/        执行中心（计划卡、运行现场、资源条、历史）
├── reports/          执行报告（摘要、卡片、AI 分析、证据、动作）
├── settings/         系统设置（分组、体检、配置、Agent Profiles）
├── shared/           HarnessBar、AiDigest、ActionChips、HarnessPanel、ApprovalSheet、RawDrawer、ProvenanceBadge、EvidenceDrawer
├── api.ts            统一 API 封装（复用 axios 实例/CSRF）
└── styles/           现有 index.module.less 拆分为 tokens + 各 surface 样式
```

- 替换现有单文件 `frontend/src/pages/harness/index.tsx`（避免继续变大）；路由：`/harness`、`/harness/assets`、`/harness/execution`、`/harness/reports`、`/harness/reports/:batchId`、`/harness/settings`；`/harness/*` 由 HarnessShell 统一承载。
- 旧页面保留为 `legacy` 懒加载（098 兜底）；主布局不再包含旧菜单（仅高级模式入口）。
- 复用现有 Arco 组件、颜色 token 与样式；新增页面沿用 096/097 的蓝白视觉与中文文案。
- 桌面客户端：097 打包脚本继续复用；`/` 进入新 Harness；登录后本地引擎地址不变。

### 9.2 前端状态与刷新

- 全局：当前项目、用户、健康、待审批数、运行中任务数（轻量轮询 10s 或事件）；沿用 `useGlobalProject`。
- 页面：数据加载函数 + 刷新按钮；HarnessPanel 会话完成/审批后触发页面刷新（通过 `onSessionDone`/`onApprovalDecided` 回调或轮询）；避免整页闪烁。
- 侧栏会话：同一时间只保留一个「页面会话」为前台；再次提交新目标时新建会话并保留旧会话入口；切页面时面板保留（或提供「继续上次页面任务」）。实现时优先简单：每页独立会话，切页收起；任务页可找回。
- `⌘K`：搜索项目内用例/批次/报告（复用 `/api/search`），回车跳转；输入自然语言时选择「作为 Harness 指令」。

### 9.3 旧页面收编

- 098：旧 `PageLayout` 路由仍存在但不在 Harness 侧栏；新增「高级模式」入口（用户菜单）打开 `/legacy` 或旧路径；旧页面顶部可加提示条（可选，低优先）。
- 新 Harness 页面使用新路径 `/harness/...`；已有 `/harness` 任务页保留。
- 099/100：逐域替换旧页；旧路由重定向；移除旧页面文件/菜单配置；`routes.ts` 只保留 Harness 路由（除 login/setup/change-password/share）。

## 10. 分阶段实施与验收

### 10.1 098：Harness 全域化 P0（本轮）

范围：
1. HarnessShell + 5 主入口 + 命令面板 + 高级模式入口；`/`、`/harness` 任务首页（保留三 Tab + 首页总览）。
2. 用例资产：用例 Tab（功能/UI/套件）+ AI 摘要 + 指令条 + 行内 AI 动作 + 批量 + 新建草稿/审批 + 原始抽屉；复用现有用例编辑组件/接口；其他 Tabs 显示「即将迁移」+ 高级模式链接。
3. 执行中心：计划卡 → 审批 → 批次运行 → 停止/重跑失败 → 报告链接；资源状态条；历史批次；保留高级执行表单。
4. 执行报告：AI 摘要 + 报告卡片 + 详情 AI 分析/证据/动作 + 原始数据抽屉；保留 HTML/PDF/分享。
5. 系统设置（仅 admin）：模型与 AI、Agent 配置（含 Profile 编辑）、配置体检、执行节点只读；其余 Tab 以旧组件嵌入新壳或链接高级模式（确保入口在 Harness 设置内，不跳旧侧栏）；非 admin 访问给出无权限提示。
6. 后端：会话 surface/context、工具族（用例/执行/报告/设置）、审批与变更记录、AI insight 缓存、overview、报告分析；迁移与测试。
7. 旧页面从主菜单隐藏；`/testcases/functional` 等仍可通过高级模式直达。

验收（必须真机 + 自动测试）：
- 根路径进入新 Harness；5 个主入口均可用；侧栏无旧菜单链接。
- 用例资产：
  - 在页面输入「给用例 805 补一条断言：status 等于 200」→ 右侧会话 → 读用例 → 写工具触发审批 → 批准 → 用例更新；刷新后行显示来源徽标；审计/`harness_changes` 有记录；拒绝则不变。
  - 新建用例草稿 → 审批 → 落库；手工编辑仍可用。
- 执行中心：
  - 自然语言「回归用例 805、806，环境 55，并发 2」→ 计划卡 → 确认 → 批次运行 → 状态/报告可查；停止/重跑失败工作。
  - 审批拒绝时不会启动批次。
- 执行报告：
  - 打开批次 #854 或新失败批次 → AI 分析有结论/根因/证据引用；「重跑失败」审批后新批次；「转用例」审批后新用例；分享链接可打开。
- 系统设置：
  - 配置体检给出真实检查结果；「测试模型连接」真实调用；「把模型改为 X」→ diff/审批 → 更新（密钥不回显）；Profile 工具白名单修改可审批落库。
- 任务/P1 保留：协作团队、知识库、固化回放、分享/PDF 从任务域可用；旧 `/harness` 会话/团队深链可达。
- 权限：非 admin 访问设置页被拒（页面 + API）；项目 A 用户不能审批/查看项目 B 会话；settings 全局写工具非 admin 被拒（策略 + 执行器）；审批决策接口对无权限用户 403/404；自审批可用。
- 回归：2402+ 单测通过；新增单测/契约；Playwright e2e 主路径；桌面打包冒烟。
- 无旧页面被当作主界面；任何 AI 写操作均需审批（测试覆盖拒绝路径）。

规模：098 约 2–3 个开发日（后端工具/摘要/会话 + 前端壳与四域 + 测试/真机/文档）；099 约 3–4 日（其余资产与运行域 + 工具）；100 约 1 日（收编/删除旧布局/发布验收）。总计约 6–8 个开发日。

### 10.2 099：全部域收编

- 接口测试、录制回放、测试数据、元素库、测试计划/轮次、我的待办、质量/视觉/影响域、调试器、客户端管理/Agent 运行、AI 生成/UI 页面/生成历史、Webhook/审计/用户/调度。
- 每域按 §6 模式接入：摘要（至少规则版 + 可用 LLM）、指令条、行内/批量动作、原始抽屉、工具；旧路由重定向到新视图。
- 验收：所有旧主菜单功能都能在 5 个 Harness 域内完成；工具覆盖各域关键写操作；旧页面不再需要。

### 10.3 100：下线旧壳与发布

- 删除旧 `PageLayout` 菜单渲染与已收编页面；旧路由重定向；`routes.ts` 收敛；文档、操作手册截图、桌面发布包；全量回归与安全复查（审批绕过、密钥、跨项目、XSS）。

## 11. 风险与对策

| 风险 | 对策 |
|---|---|
| 写操作被 Agent 误改/误删 | 写工具默认审批 + diff/目标预览；删除展示影响；拒绝路径测试；审计/变更记录 |
| LLM 慢/不可用/费用高 | 摘要缓存 5min + 规则兜底；报告分析按需生成；短提示词；超时 20s；统计不调 LLM |
| 会话上下文泄漏/串项目 | context 仅存 ID/白名单字段；后端生成摘要；工具按 session.project_id 校验；跨项目拒绝 |
| 密钥泄漏 | 设置接口只返回「已配置」；工具/审批/日志/会话不接收回显；更新只写新值；测试脱敏 |
| 旧页面收编不彻底，用户再次迷路 | 098 隐藏旧菜单 + 高级模式；主入口 5 项固定；099 完成全部域；验收清单逐项检查 |
| 两套 UI 并存导致风格割裂 | 098 新页面不复用旧布局；旧组件仅作为抽屉/高级模式；tokens 与组件统一 |
| 批量/管理效率下降 | 保留表格、筛选、批量、导入导出、抽屉精确编辑；AI 是加速器不是唯一路径 |
| 测试面大、回归风险 | 复用现有 service/接口；新增工具单测/审批契约；Playwright 真机；兼容旧 API |
| 报告/分析被误认为权威 | 标注 AI 生成/规则摘要/来源；引用 run/artifact；置信度；保留原始数据入口 |

## 12. 设计决定与待确认问题

### 12.1 已定（我基于仓库现状与 builder check 暂定，均可纠正）

1. **旧工作台去留**：098 从主菜单隐藏，仅「高级模式」可达，旧路径/深链继续可用（带顶栏提示）；099 逐域重定向；100 删除旧布局与旧页面。098 不删除旧页面文件，避免迁移期回归。
2. **范围**：098 = 新 Harness 壳 + 四个核心域（任务首页、用例资产核心、执行中心、执行报告、系统设置核心）+ 保留 096/097 全部 P1 能力；其余旧页面（接口/录制/数据/元素/测试计划/质量/视觉/影响域/调试/客户端/Agent 生成/Webhook/审计等）排入 099，旧布局下线排入 100。若要求 098 一次性迁移全部页面，工期约 6–8 日且回归面显著增大；默认按分阶段执行。
3. **P1 成果**：协作团队、知识库、固化回放、会话分享/PDF 全部保留在任务域；`/harness` 仍是任务首页，旧会话/团队深链保留或重定向；不删 API。
4. **主入口**：任务 / 用例资产 / 执行中心 / 执行报告 / 系统设置；路由 `/harness/*`；`/` 重定向到 `/harness`。
5. **会话**：每页一个右侧页面会话，`surface` + `context` 创建时固化；同一会话可继续用自然语言指定其他对象；页面会话与任务会话同表同模型；`settings` 会话仅 admin，默认 `platform-admin` profile，可用全局 `project_id=None`；assets/execution/reports 必须项目绑定。
6. **审批权限**：允许自审批（审批是确认 Agent 动作，不是同行评审）；有会话项目访问权的用户可审批项目内动作；全局设置/Profile 写工具仅 admin；审批决策接口补项目与 admin 校验；不引入新角色。不提供 `auto_approve_tools`；write/destructive 一律 `approval`。
7. **草稿**：不建草稿表；待确认写操作 = `agent_approvals`；批准后执行并写 `harness_changes`/审计；拒绝不落库；预览/diff 放在审批参数与展示中。
8. **执行计划**：不落库；`platform_execution_plan` 返回预览；手工用户点计划卡「确认执行」（UI confirm），Harness `platform_execution_start`（写工具审批）；确认后调用现有 `batch-run`。
9. **报告**：AI 分析由 `POST /api/harness/reports/{batch_id}/analyze` 同步生成（≤20s，30 分钟缓存；失败规则兜底）；GET 不调 LLM；不引入分析 worker。转缺陷复用 `create_defect_report` → `api_ai_analyses(kind='defect')`，不新建缺陷体系。
10. **模型配置**：编辑现有 `ai_configs` 单行（model/api_base/temperature/max_context_tokens/enable_thinking/api_key）；`api_key` 只写、`***`/缺省保持不变、拒绝空串；更新后 `invalidate_agent_cache()`，新调用生效，无需重启；per-agent 覆盖只读。复用 `POST /api/ai/test`。
11. **Profile**：098 只改现有 Profile 字段（不新建/删除）；给内置 Profile 增补新工具；`seed_builtin_profiles` 改为「新建时写默认；未被修改的内置 Profile 才同步代码默认值，用户改过后保留」；新增 `platform-admin` 内置 Profile 仅 admin 可用；Profile/模型等全局写工具审批 + admin 双重校验。
12. **Alembic**：`098_harness_native` 的 `down_revision = "094_batch_lifecycle"`；096/097 保持启动期幂等 DDL，不回填伪造的 097 Alembic 基线；098 新表/列同时加入启动期 DDL 与 `schema_guard`。
13. **AI 摘要**：页面 digest 5 分钟缓存、GET 不调 LLM（`?refresh=1` 或页面「刷新」才同步 ≤20s 调用）；`source/model/generated_at` 明示；失败/未配置模型回落规则摘要。
14. **报告转缺陷工具**：`platform_report_to_defect` 取失败 run_id（不传则取该批第一个失败 run），调用 `create_defect_report`，返回 `analysis_id` / 标题 / markdown / 证据包链接。
15. **审批与旧 `approval_tools`**：现有 profile 的 `approval_tools` 继续生效；新写工具不依赖列表即审批。

### 12.2 需要你确认（默认按上面执行，不改也可直接开工）

- **旧工作台**：098 先隐藏（保留高级模式），099 完成后再删；还是希望 098 就直接删掉旧页面/旧布局？（默认：先隐藏。）
- **范围**：098 先做「壳 + 任务/用例资产/执行中心/执行报告/系统设置」并保留 P1，其余页面 099/100 收编；还是要求本轮一次性全部页面迁移？（默认：分阶段。）
- **设置权限**：系统设置（模型/Profile/工具/节点）仅 admin 可进入与发起写操作；普通用户只看业务域。若需要普通用户可改个人级设置，请在批准时说明。（默认：admin。）

## 13. 附：与现有 096/097 的衔接

- 保留：`/api/agent/*` 会话/审批接口、`/api/harness/teams/*`、知识库、报告/分享/PDF、固化回放、`harness_profiles`、审批文件存储、`harness_artifacts`、`harness_events`。
- 复用：旧 `testcases`、`/api/reports/*`、`/api/testcases/batch-run`、`/api/settings`/`api configs` 等 REST/service；新页面不重写引擎。
- 迁移：`/harness` 现有三 Tab 内容拆入 `home/`，保持 URL `/harness` 兼容；旧分享链接保持。
- 工具：现有 18 个名称不变；新工具增补进内置 Profile 默认 `tool_allowlist`；`seed_builtin_profiles` 改为只填充/未修改的内置 Profile 才同步默认值，避免 098 中的 Profile 编辑被覆盖；`platform-admin` 仅 admin 的 settings 会话使用。

## 14. 实施状态（2026-12-24）

- 098 已按本设计落地：后端原生工具/服务/REST（Task 1–7）、前端 Harness 壳与五域页面（Task 8–13）、真机验收/测试/桌面打包/文档（Task 14）。
- 交付物：`docs/098-harness原生工作台.md`、`docs/screenshots/098/`、分支 `098-harness-native`（已合 master）。
- 验证：全量单测 2479 passed；Harness 契约 7 passed；前端 `tsc` + `build` 通过；Docker `voyantest:098-harness` 与桌面 098 冒烟通过。
- 后续（099/100）：收编测试用例管理、接口测试、录制回放、质量治理等旧页面；删除 `/harness/legacy`；评估个人级设置与独立分析 worker。
