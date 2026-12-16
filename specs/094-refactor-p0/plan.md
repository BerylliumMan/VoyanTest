# 094 Implementation Plan

## 技术上下文

- 后端：FastAPI + SQLAlchemy async；现有 `app/services/batch_finalize.py`、`app/services/notifications.py`、`app/services/control_store.py`。
- 权限：`app/auth.py::get_user_project_filter` 为现有唯一过滤函数；重复 helper 位于路由与服务中。
- 迁移：`alembic/versions/` 最新为 `092_agent_harness.py`；幂等 DDL 在 `app/main.py::_run_startup_init`。
- 测试：pytest；`tests/contract/conftest.py` 使用文件 sqlite 与会话 wrapper。

## 阶段

### Phase 1 — 权限层（US2）
1. 新建 `app/services/access.py`（canonical 实现）。
2. 替换 19 处重复定义：api_test 13 路由 + quality/common + chat/conversations + visual_router + agent_harness + test_plan；保留 `_ensure_project_access` 别名导入。
3. 加 `tests/unit/test_access_layer.py`：语义测试 + 架构守卫（扫描无本地 def）。

### Phase 2 — 批次生命周期（US1）
1. `RunBatch.finalized_at`：`app/models/batch.py`、`alembic/versions/094_batch_lifecycle.py`、`app/main.py` DDL（放 `app/bootstrap/ddl.py`）。
2. `finalize_batch` 幂等抢占（条件 UPDATE；失败回滚标记）。
3. 新建 `app/services/batch_lifecycle.py`（run/spawn）。
4. 迁移入口：execution `_server`（batch/单例/debug/模块/项目）、`_client`（批次/分片/队列）、recordings 回放、api_test scenarios、impact_areas、ui_impact、api_change_plans、test_cycle、batch_rerun、main 定时任务、agent_harness tools、agent_bridge、queue_worker。
5. `notify_batch_completed` 保留为 `finalize_batch` 兼容包装；旧调用（若未迁移）与 wrapper 幂等共处。
6. 单测：并发 finalize 幂等、异常收敛、wrapper；契约回归。

### Phase 3 — main.py DDL 拆分（US3）
1. 脚本切片 270–1298 行 DDL 到 `app/bootstrap/ddl.py`；`apply_startup_ddl(engine)`（模块内按 `app.database.AsyncSessionLocal` 取值，便于测试替换）。
2. `main._run_startup_init` 调用；保留种子提示词与 admin 初始化。
3. 校验 `main.py` 行数、语法、导入；跑启动相关单测与镜像启动。

### Phase 4 — 验证与交付
- 全量单测、受影响契约、ruff；重建镜像 `voyantest:094-refactor`，重启 API+worker，health/login/alembic/schema guard。
- 提交（按模块分 commit 或单 commit）、合并 master、推送 local + GitHub；更新 tasks.md 与评估文档。

## 风险与回滚

| 风险 | 缓解 |
|---|---|
| finalize 迁移改变通知时机/接收人 | wrapper 透传原 `user_id`；通知保持原 `finalize_batch` 逻辑；先跑受影响单测+真机冒烟 |
| 重复 finalize 导致重复重试 | `finalized_at` 条件抢占；失败回滚标记；单测并发 |
| 权限语义变化（None/文案） | 默认语义与旧实现一致（非成员 403 文案「无权访问该项目」）；optional 显式；契约全绿 |
| DDL 搬移遗漏/顺序变化 | 机械切片、顺序不变；启动日志与 `_ddl` 告警不变；镜像启动 + schema guard 验证 |

回滚：按提交 revert；`finalized_at` 可空列旧代码忽略；access 模块保留旧导入别名。
