# 058 迁移治理：Alembic 基线 + Schema 漂移门禁

## 背景
运行时靠 `Base.metadata.create_all` 与 `app/main.py` 手写幂等 DDL 演进，Alembic 仅有两个早期 revision；新装/升级无法用 `alembic upgrade head` 得到当前 schema，也无法在 CI 提前发现模型与库结构漂移。

## 用户故事
### US1 新装可用 Alembic 建库（P1）
作为运维，我在空库执行 `alembic upgrade head`，得到与 ORM 模型一致的表、列、索引；随后启动应用无需再补列。

### US2 启动时发现漂移（P1）
作为开发者，应用启动或 CI 执行 `python -m app.services.schema_guard` 时，能看到缺失表/列/索引；严格模式下启动失败并指出对象名。

### US3 CI 迁移门禁（P1）
CI 在 PostgreSQL 上执行 `alembic upgrade head` + schema guard，任何模型新增但未同步迁移的改动会失败。

## 功能需求
- FR-001 新增 revision `058_schema_sync`（down_revision=`a1b2c3d4e5f6`）：以 `Base.metadata` 为真源补建缺失表、缺失列（nullable 添加）、缺失索引；重复执行安全。
- FR-002 `app/services/schema_guard.py` 提供 `inspect_schema(engine)` 返回 `{missing_tables,missing_columns,missing_indexes}`，并提供 `--check` CLI（缺失则退出码 1）。
- FR-003 配置 `schema_guard_enabled=True`、`schema_guard_strict=False`；启动完成 DDL 后执行检查，普通模式 warning，严格模式抛错。
- FR-004 CI 新增 `migrations` job：PostgreSQL 16 服务 + `alembic upgrade head` + `schema_guard --check`。
- FR-005 文档说明：存量库首次接入执行 `alembic stamp head`，新库执行 `alembic upgrade head`。

## 非目标
- 不删除/重命名列（破坏性变更仍需人工 revision）。
- 不把启动期手写 DDL 全部删除；存量部署兼容优先。
- 不引入第三方迁移框架。

## 验收
- 空库 `alembic upgrade head` 后 `schema_guard --check` 通过。
- 当前生产库 `schema_guard --check` 通过。
- 单测覆盖：缺表/缺列/缺索引检测；迁移 revision 可被 Alembic 识别。
