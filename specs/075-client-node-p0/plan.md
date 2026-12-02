# 075 Plan

- 纯增量：协议字段、客户端启动参数、调度过滤、证据接口、新表 storage_states。
- 客户端：`AgentClient` 增加 labels/node_name/instance_index/instance_count/version 上报；`cli_entry --instances/--label` 用 asyncio.gather 启动 N 个实例。
- 服务端：`AgentInfo/AgentRegistration` 扩字段；`agent_manager.register` 透传；`_client.batch_run` 标签过滤 + 空闲选择；`RunBatch.storage_state_id`。
- 证据：复用已有 `reports/.../screenshots|evidence` 目录，run 记录 `report_path` 推导目录；新增 zip 接口。
- 登录态：`StorageState` 模型 + service + `/api/projects/{pid}/storage-states` 路由；`core/storage_state.py`（capture/apply）；`_orchestrator` 在 network profile 应用后注入；`_server/_client/queue_worker` 透传。
- 迁移：`alembic/versions/075_client_node_p0.py`（storage_states 表 + run_batches.storage_state_id + DDL 幂等）。
