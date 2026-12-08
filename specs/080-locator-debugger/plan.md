# 080 实施计划

## 模块
1. 元素库
   - `app/models/element.py::UiElement`
   - `core/locator_chain.py`：解析/规范化/生成 Python 定位表达式
   - `app/services/element_library.py`：CRUD、sync_from_case、heal
   - `app/routers/element_router.py`
   - `alembic/versions/080_ui_elements.py` + main 索引 DDL
2. 定位链回放
   - `core/replay_resolve.py`：`locator_chain` → strategy=codegen_chain
   - `core/script_templates.py`：生成 `_vt_locate` 链探测代码
3. 调试器
   - `core/debug_session.py`：状态机 READY/RUNNING/PAUSED/STEPPING/FINISHED/FAILED
   - `core/runner/_orchestrator.py`：单用例调试入口，逐步执行回调
   - `app/routers/debug_router.py`：REST + WebSocket
   - 前端 run-debug 改造
4. 前端元素库页面
   - `frontend/src/pages/elements/index.tsx`、routes/locale/layout

## 数据模型
ui_elements(id, project_id, parent_id, name, description, is_folder, locator_type,
locator_value, locator_chain JSON, shared, created_by, created_at, updated_at)
唯一约束 (project_id,parent_id,name)。

## 调试协议
客户端→服务端：`{cmd:"start|pause|next|continue|retry|until|stop", step_order?}`
服务端→客户端：`{type:"state", state, current_step, done_steps, error?}`、
`{type:"log", level, message, step_order}`、`{type:"done", status}`。

## 验收
单测 + 契约 + 前端 build + 真机调试一条用例；镜像 voyantest:080。
