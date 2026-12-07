# 079 计划

- `core/browser_probe.py`：新增 `COUNT_SELECTOR_FN` 与 `count_selector(caller, selector)`，经 `browser_evaluate` 返回 count/visible/first。
- `app/config.py`：新增 `strict_element_action: bool = True`。
- `core/agent_runner/runner.py`：`ToolRegistry.execute` 对 `_ELEMENT_ACTIONS` 的 CSS 选择器（非 snapshot ref、非 `text=`）先探测；0/多/不可见返回错误，探测失败则放行。
- 测试：`tests/unit/test_element_precheck.py`。
- 部署：重建 voyantest:079，API+worker 重启，health 200。
