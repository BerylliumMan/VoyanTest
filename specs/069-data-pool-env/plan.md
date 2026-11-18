# 069 实现计划

## 数据模型

- test_data_pools(id, project_id, environment_id, name, description, enabled, created_by, timestamps)
- test_data_items(id, pool_id, item_key, item_value, is_secret, description, timestamps)
- 迁移 `alembic/versions/069_data_pools.py`（down_revision=068_impact_areas）

## 服务

`app/services/data_pools.py`：CRUD、`item_dict(mask)`、`pool_dict`、`resolve_values`、`validate_for_run(project/environment 校验)`。

## API

- GET/POST `/api/projects/{project_id}/data-pools`
- GET/PATCH/DELETE `/api/data-pools/{id}`
- GET/POST `/api/data-pools/{id}/items`
- PATCH/DELETE `/api/data-pool-items/{id}`
- GET `/api/data-pools/{id}/resolve`

## 执行注入

- `BatchRunRequest.data_pool_id`
- `_server.py` 校验后取变量 → `run_batch_test_cases(extra_variables=...)`（队列 payload 同步携带）
- orchestrator 将 `extra_variables` 传给 `run_api_case_server(case_variables=...)`；`_parallel` 并发路径同样传递

## 测试

- unit：脱敏/resolve/环境隔离/重复名/跨项目
- contract：CRUD、脱敏、resolve、删除
