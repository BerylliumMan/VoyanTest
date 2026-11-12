# 060 实施计划
- `app/config.py`：`step_screenshots_enabled=True`。
- `core/agent_runner/runner.py`：observe 时按开关强制截图并保存 `turn_XX_observe.png`；`_collect_journal_entry` 写 `step_screenshots[idx]`。
- `core/agent_bridge.py`：客户端 OTA 路径同样按开关每轮请求截图，并用 journal 映射传入步骤日志。
- `core/step_logs.py`：`build_case_step_logs` 新增 `screenshots` 参数。
- `core/runner/_orchestrator.py`：传入 `runner.step_screenshots`；最终截图不再覆盖已有步骤图，改为追加一行。
- 测试：`tests/unit/core/test_step_logs.py` 增加映射用例；真机两步骤用例验证。
