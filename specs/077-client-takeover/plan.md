# 077 实现计划

- 协议：`agent/models.py` 增消息类型；`core/agent_bridge.py` RUN_START 带 batch_id。
- 客户端：`agent/client_core.py` 记录 active_batch_id，新增截图/点击/输入/按键/控制请求方法。
- 服务端：`agent/router.py` 处理 client_control，写 `app/services/control_store.py`，停止时调用 `execution_control` + `cancel_remaining_batch_runs`。
- GUI：`agent/gui/takeover.py`（CTkToplevel，截图轮询 + 坐标映射 + 输入 + 暂停/停止）；`agent/gui/app.py` 托盘菜单接入。
- 测试：`tests/unit/test_client_control.py`；GUI 用 py_compile。
