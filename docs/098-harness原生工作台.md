# 098 Harness 原生工作台

> 2026-12-24。把 `/harness` 从「一个 Agent 会话页」升级为以 Harness 为第一入口的原生工作台：
> 任务、用例资产、执行中心、执行报告、系统设置五个域都有 AI 摘要、AI 指挥台与原生工具/审批闭环。
> 设计见 [`docs/superpowers/specs/2026-12-24-harness-native-workspace-design.md`](superpowers/specs/2026-12-24-harness-native-workspace-design.md)，
> 实施计划见 [`docs/superpowers/plans/2026-12-24-harness-native-workspace.md`](superpowers/plans/2026-12-24-harness-native-workspace.md)。

## 入口与路由

| 路由 | 页面 | 说明 |
|---|---|---|
| `/harness` | 工作台 | 总览、待审批、洞察、任务工作台（保留 096/097 P1 面板：知识库/团队/会话操作） |
| `/harness/assets` | 用例资产 | 功能 / UI / 接口用例、套件、变更记录；缺断言/缺步骤/未执行/近 7 天失败筛选；断言编辑器 |
| `/harness/execution` | 执行中心 | 资源条、发起执行、测试计划与轮次、活动批次轮询、停止、最近批次 |
| `/harness/reports` | 执行报告 | 报告列表/详情、失败分析（规则/LLM）、转用例/转缺陷/重跑失败/分享（HTML/PDF） |
| `/harness/settings` | 设置（仅 admin） | AI 模型、系统体检、Profile 编辑、执行资源、工具风险、最近变更 |
| `/harness/legacy` | 旧工作台 | 高级模式入口，保留旧页面与深链兼容 |

登录后默认进入 `/harness`；侧栏五个入口。旧 `/dashboard`、`/testcases` 等页面路由保留，
在「高级模式」菜单中进入。旧 `/harness` 三 Tab 内容已拆入 `home/`，旧分享链接保持可用。

## 五域能力

- **工作台**：`GET /api/harness/overview` 聚合待审批、运行中批次、失败批次、用例缺口、报告域摘要；
  `GET /api/harness/insights?surface=home|assets|execution|reports|settings` 规则/LLM 摘要，GET 不调模型；
  页面「刷新分析」或 `?refresh=1` 才同步生成（5 分钟缓存，LLM 失败规则兜底）。
- **用例资产**：`GET /api/harness/changes` 变更留痕（Harness 来源徽标、会话跳转、原始抽屉）；
  `GET /api/harness/assets/health` 缺断言/缺步骤/从未执行/近 7 天失败（`never_run_ids`、`recently_failing_cases`）；
  手工编辑用例走 `PATCH /api/testcases/{id}`，保存步骤/断言会写 `harness_changes`。
- **执行中心**：计划/轮次复用现有 `/api/plans`、`/api/cycles`；资源条 `GET /api/harness/execution/resources`；
  批次提交 `POST /api/testcases/batch-run`、停止 `POST /api/reports/batches/{id}/stop`。
- **执行报告**：`GET /api/harness/reports`、`GET /api/harness/reports/{batch_id}`；
  `POST /api/harness/reports/{batch_id}/analyze`（规则/LLM，30 分钟缓存，`force=true` 重新分析）；
  `POST /api/harness/reports/{batch_id}/share` 生成只读 HTML/PDF 链接；公开地址 `/api/harness/share/{token}`。
- **设置**：`GET/PUT /api/config/ai`、`POST /api/config/ai/test`；`GET /api/harness/settings/overview`、
  `POST /api/harness/settings/check`、`PUT /api/harness/profiles/{id}`（均 admin）。
  AI Key 只写不读，回显 `******`，留空保持原值。

## 原生工具与审批

098 新增 25 个原生工具（总数 43），按域：用例资产读写/断言建议、执行计划/启动/停止/重跑/批次/资源、
报告分析/转用例/转缺陷/分享/列表详情、设置体检/模型/Profile/Worker/知识、变更/摘要/团队等。
所有 write/destructive 工具默认 `approval`：

1. Agent 调用写工具 → 生成 `agent_approvals`（含 `before/after` 预览、风险等级、所属会话/项目）；
2. 用户在会话审批卡或「待审批」中批准/拒绝；
3. 批准后 loop 执行 `apply_write` 落库并写 `harness_changes`/审计；拒绝不落库；
4. 同一审批重复决策/重复执行幂等，跨项目/非 admin 校验在服务与接口两层做。

## 权限与安全

- `settings` 会话与全局设置/Profile 写工具仅 admin；普通用户 403。
- assets/execution/reports 会话绑定项目；项目访问权复用 `app/services/access.py`。
- 报告分享只读 token，匿名可打开 HTML/PDF；分享链接含令牌，不公开转发。
- 工具参数、审批预览与变更记录中的敏感值沿用既有脱敏；AI Key 不回显。

## 验证

- 单测：`venv/bin/python -m pytest tests/unit -q` → **2479 passed**（2026-12-24）。
- 契约：`tests/contract/test_harness_native_api.py`、`test_harness_session_contract.py`、`test_harness_p1_api.py` → **7 passed**；
  覆盖总览/洞察/变更、报告分享与权限、设置/Profile/资源/admin 门禁、审批决策权限、surface/context 校验。
- 前端：`npx tsc --noEmit`、`npm run build` 通过；入口 `assets/index.def37447.js`。
- 真机（Docker 8002，镜像 `voyantest:098-harness`）：登录→`/harness`，五页加载、h1 正确、console error 0；
  用例资产缺断言筛选、新建用例弹窗、报告分享弹层、设置体检均实测通过。
- 截图：[`docs/screenshots/098/`](screenshots/098/)。

## 部署

- Docker：`voyantest` / `voyantest-worker-1` 运行 `voyantest:098-harness`（8002），健康 200。
  回滚容器 `voyantest-rollback-097` / `voyantest-worker-rollback-097` 已停止保留。
- 桌面客户端：`/vol1/1000/tools/voyantest/098-harness/VoyanTest-linux-x64`（Electron 外壳 + 本地引擎 +
  新前端）；已启动冒烟：本地引擎 `127.0.0.1:33105`，登录后进入新 `/harness`。

## 已知边界与后续

- 098 只迁移五个主入口；测试用例管理、接口测试、录制回放、质量治理等旧页面仍在「高级模式」，计划 099/100 收编。
- 旧工作台页面保留在 `/harness/legacy`，099 完成迁移后再删除。
- 计划/轮次仍复用旧 REST，不落新表；执行计划预览不落库。
- 报告 AI 分析为同步请求（≤20s），未引入独立分析 worker；LLM 失败回落规则。
- 非 admin 设置页仅展示只读提示，直接 API 403；个人级设置待 099 评估。
