# 058 实施计划

## 技术上下文
- Alembic 1.18.4，异步 env.py 已存在，`DATABASE_URL` 由 `app.config.get_settings()` 读取。
- 模型元数据入口 `app.db_models.Base`（已导入全部模型）。
- 迁移目录 `alembic/versions/`，当前 head `a1b2c3d4e5f6`。

## 结构
- `alembic/versions/058_schema_sync.py`：幂等同步 revision。
- `app/services/schema_guard.py`：检查器 + CLI。
- `app/main.py`：启动末尾调用（受配置控制）。
- `app/config.py`：两个开关。
- `.github/workflows/ci.yml`：`migrations` job。
- `tests/unit/test_schema_guard.py`。
- `docs/迁移治理.md`。

## 迁移算法
1. `Base.metadata.create_all(bind)`：补缺失表及表级索引。
2. `inspect(bind)` 遍历已有表：缺失列用 `ALTER TABLE ... ADD COLUMN`（可空、无默认），类型取模型列类型。
3. 缺失索引用 `CREATE INDEX IF NOT EXISTS`。
4. downgrade 空操作（只增不删）。

## 验收步骤
1. 空库 upgrade head → guard 0 缺失。
2. 业务库（已有 schema、无 alembic_version）stamp head → guard 0 缺失。
3. 故意删一列/索引 → guard 报出。
4. CI job 本地用相同 SQL 验证。
