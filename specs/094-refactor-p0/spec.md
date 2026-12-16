# Feature Specification: 094 重构 P0（批次生命周期 / 项目权限层 / 热点拆分）

**Feature Branch**: `094-refactor-p0`
**Created**: 2026-12-16
**Status**: Done（2026-12-16 合入 master）
**Input**: 用户（m19679）「按你的来吧」：按 094 重构评估先落地 P0 第 1、2 项，并输出评估/拆分方案。

## 背景

项目经 048–093 连续迭代后出现结构性债：批次收尾分散（28 处建批次、20+ 处 notify/finalize，审计连续发现漏收尾/暂停失效）、项目权限校验 19 份重复实现（95 文件/149 处直接引用 `get_user_project_filter`）、`main.py` 内约 1000 行启动 DDL。用户询问是否重写；结论是不重写、做增量结构重构。

## 用户故事

### US1 统一批次生命周期（P1）
作为维护者，所有批次的执行任务都通过一个生命周期包装器启动；任务成功/异常/取消后都会恰好 finalize 一次（等待完成→失败摘要→自愈重试→通知），不再依赖各入口手写 `notify_batch_completed`。

**独立验证**：模拟两个并发 finalizer 调用同一批次，只有一个执行通知/重试；执行任务抛异常时批次仍被收敛到终态并写 failure_summary。

### US2 统一项目权限层（P1）
作为维护者，新代码只从一个模块调用项目权限校验；历史重复实现全部删除并保留调用兼容。行为与现有测试一致（admin 放行、非成员 403、可选场景 `None` 放行）。

**独立验证**：架构守卫测试扫描 `app/` 不存在本地 `def _ensure_project_access/ensure_project_access/_check_project_access`；现有权限契约测试全绿。

### US3 热点文件拆分之 main.py（P2）
作为维护者，`app/main.py` 不再承载约 1000 行幂等 DDL 列表；启动行为、DDL 顺序、lock/statement timeout、告警语义保持不变。

**独立验证**：`main.py` 行数显著下降；`tests/unit/test_schema_guard.py` 等启动相关测试与镜像启动 schema guard 通过。

### US4 旧路径处置（P2）
输出旧 Harness（`/api/harness` + `core/harness`）处置清单与风险说明，本轮保持兼容不删除。

## 需求

- FR-001 `app/services/access.py` 提供 `allowed_project_ids`、`ensure_project_access`、`ensure_project_access_optional`、`can_access_project`、`project_scope`、`require_project_admin`。
- FR-002 删除全部重复的本地权限 helper；`app/services/test_plan.py`、`app/routers/quality/common.py`、`app/services/agent_harness.py` 保留同名导入以兼容既有调用。
- FR-003 新增架构守卫测试：`app/` 下只允许 `app/services/access.py` 定义这些 helper；`get_user_project_filter` 仍由 `app/auth.py` 导出（兼容旧导入）。
- FR-004 `app/services/batch_lifecycle.py` 提供 `run_batch_and_finalize`、`spawn_batch_task`（后台任务包一层 finalize，异常记日志并确保收敛）；后台任务异常记日志并确保 finalize。
- FR-005 `RunBatch` 新增可空 `finalized_at`；`finalize_batch` 用条件 UPDATE 幂等抢占；异常回滚标记后可重试；成功路径保持原通知/重试/摘要语义。
- FR-006 迁移所有 `notify_batch_completed` 调用：新启动入口（testcase execution/模块/项目、recordings 回放、impact/ui_impact/change_plans/test_cycle/batch_rerun）通过 `batch_lifecycle` 启动；已在任务内部持有批次收尾责任的链路（client 分片/批次、api_test scenarios、main 定时任务、harness tools、agent_bridge、queue worker）改为直接调用幂等 `finalize_batch`（不重复通知/重试）；`notify_batch_completed` 仅保留为兼容包装，生产代码无调用。
- FR-007 `app/bootstrap/ddl.py` 承接 `main._run_startup_init` 的 DDL 与种子提示词前逻辑；`main` 调用之；`alembic` 新增 `094` 迁移添加 `run_batches.finalized_at`。
- FR-008 不改 API 契约、不改前端；`finalized_at` 对旧代码透明。

## 成功标准

- SC-001 全量单测 ≥ 2378 全绿；受影响契约（execution/report/impact/test_management/agent_harness/queue 等）全绿。
- SC-002 `ruff --select F821,F811,E9 app core agent` 通过。
- SC-003 架构守卫：无重复权限 helper；`main.py` 行数 < 1300。
- SC-004 镜像 `voyantest:094-refactor` 启动 health 200，alembic head=`094`，schema guard 为空。
- SC-005 并发重复 finalize 仅触发一次通知/重试（单测覆盖）。
