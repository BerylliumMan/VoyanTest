# 064 数据模型

## frontend_repo_bindings

| 列 | 类型 | 说明 |
|---|---|---|
| id | int PK | |
| project_id | int FK projects.id CASCADE, unique | 一个项目一个前端绑定 |
| repo_url | varchar(500) | |
| branch | varchar(200) default main | |
| auth_type | varchar(16) default https_token | https_token/ssh_key |
| auth_secret | text nullable | 加密存储 |
| source_root | varchar(300) nullable | 前端子目录 |
| sync_mode | varchar(16) default manual | manual/scheduled（064 只用 manual） |
| last_sync_at | timestamptz nullable | |
| last_commit | varchar(64) nullable | |
| last_error | text nullable | |
| created_by | int FK users.id SET NULL | |
| created_at/updated_at | timestamptz | |

## ui_pages

| 列 | 类型 | 说明 |
|---|---|---|
| id | int PK | |
| project_id | int FK CASCADE | |
| route | varchar(500) | 规范化路径，如 `/users` |
| name | varchar(200) | 页面名/路由 name |
| component_path | varchar(500) nullable | 相对仓库路径 |
| page_title | varchar(300) nullable | 运行时标题 |
| status | varchar(16) default active | active/dynamic/offline/failed |
| elements | JSON | `[{role,name}]` |
| screenshot_path | varchar(500) nullable | 相对仓库根 |
| last_seen_commit | varchar(64) nullable | |
| last_crawled_at | timestamptz nullable | |
| created_at/updated_at | timestamptz | |

唯一约束 `uq_ui_pages_project_route(project_id, route)`；索引 `(project_id,status)`。

## ui_page_case_links

| 列 | 类型 | 说明 |
|---|---|---|
| id | int PK | |
| page_id | int FK ui_pages CASCADE | |
| case_id | int FK test_cases CASCADE | |
| source | varchar(16) default generated | generated/manual |
| created_at | timestamptz | |

唯一约束 `(page_id, case_id)`；索引 case_id。

## ui_generation_sessions

| 列 | 类型 | 说明 |
|---|---|---|
| id | varchar(64) PK | uuid |
| project_id | int FK CASCADE | |
| environment_id | int nullable | |
| page_ids | JSON | |
| status | varchar(16) | completed/failed |
| cases | JSON | 生成并校验后的用例 |
| warnings | JSON | |
| created_by | int FK users.id SET NULL | |
| created_at | timestamptz | |

## 迁移

- 启动幂等 DDL 建 4 表 + 索引（SQLite/PostgreSQL 兼容用 `CREATE TABLE IF NOT EXISTS` 由 `Base.metadata.create_all` 覆盖；PostgreSQL 额外索引用 `CREATE INDEX IF NOT EXISTS`）。
- Alembic `064_ui_from_frontend.py`，down_revision=`063_code_api_cases`。
