# 069 测试数据池与环境隔离

## 用户故事

- US1：测试人员在项目下维护数据池（key/value，可标 secret），API 用例用 `{{key}}` 引用。
- US2：数据池可绑定环境；执行时必须使用同一环境，禁止跨环境复用生产数据。
- US3：执行时选择数据池，池内变量作为运行时变量注入 API 用例（优先级最高）。
- US4：接口/列表默认脱敏 secret 值，仅 resolve 接口返回明文（供执行/调试）。

## 功能需求

- FR-001 项目级数据池 CRUD；同项目名称唯一。
- FR-002 数据池变量 CRUD；变量名项目内池内唯一；值明文存储、列表脱敏。
- FR-003 数据池可绑定 environment_id；校验环境一致，否则 400。
- FR-004 批量执行请求支持 data_pool_id；变量以运行时变量注入 API 用例；仅服务端执行支持。
- FR-005 队列执行（queue_enabled）同样携带数据池变量。
- FR-006 迁移、DDL、单测、契约测试与文档。

## 非目标

- 变量按数据集行组合（现有 dataset 机制）
- 加密存储（沿用平台明文存储+脱敏展示决策）
- 服务虚拟化（另立）

## 追加：服务虚拟化（US5）

- US5：测试人员把外部依赖前缀映射到本地桩/模拟服务，执行时自动重写 API 请求 URL。
- FR-007 `virtual_services(project_id,name,match_prefix,target_prefix,environment_id,enabled)`。
- FR-008 仅重写 `api_spec.steps[].request.url`，长前缀优先；服务绑定环境时只在该环境生效。
- FR-009 重写不修改用例原文（deepcopy）；禁用的服务不生效。
