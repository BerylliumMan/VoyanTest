# Plan 078

## 改动点
- `app/config.py`：`strict_locator_enabled=True`。
- `core/script_templates.py::_emit_locator_action`：严格模式不补 `.first`。
- `core/script_synthesize.py`：提示词改为“严格模式下不得用 .first 掩盖多匹配”；`harden_locators_with_first`/模板加固按开关分流。
- `core/compiled_script.py`：`steps_content_hash` 加入 `SYNTH_VERSION`，使旧缓存失效。
- `agent/client_core.py`：`_handle_run_compiled_script` 捕获异常并翻译 strict mode violation。
- 测试：`tests/unit/test_strict_locator.py`（4–6 条）。

## 风险
旧用例若依赖 `.first` 蒙对会开始失败，这是预期；开关可回滚。
