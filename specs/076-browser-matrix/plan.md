# 076 实现计划

- 模型/迁移：`RunBatch.browser`、`RunBatch.device_profile`；`alembic/versions/076_browser_matrix.py`；`app/main.py` 幂等 DDL。
- 仿真：`core/device_emulation.py`（preset/normalize/apply），MCP `browser_resize` + CDP Emulation。
- 执行链路：`_server.py` 校验/落库/透传；`queue_worker.py`；`_orchestrator.py` 的 `browser_override`、`device_profile`（服务端 UI 与客户端 AgentBridge 两条链路）；`agent/client_core.py` 应用。
- 报告：批次详情回显 browser/device_profile。
- 前端：testcases 批量弹窗浏览器多选 + 设备预设，多浏览器循环提交；reports 展示 Tag。
- 测试：`tests/unit/test_device_emulation.py`、`tests/contract/test_browser_matrix_api.py`；真机 chromium+iphone_15、firefox。
