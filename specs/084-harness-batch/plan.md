# 084 Plan

## 模块
- app/config.py：harness_ui_enabled=False、harness_ui_max_retries=1。
- core/harness/heal.py：page 级自愈（元素库链探测→LLM 候选→真实验证→写回）。
- app/services/locator_heal.py：抽出 `suggest_candidates(snapshot,intent,old_chain)` 与 `writeback_candidate(...)` 供 harness 复用。
- core/harness/runner.py：步骤失败后触发 heal，成功则重试当前步骤；trace 记录 heal。
- core/runner/_orchestrator.py：`_run_harness_case_in_batch(...)` + `run_test_case_via_agent` 入口钩子与 OTA 回退。
- tests/unit/test_harness_batch.py、tests/contract/test_harness_batch_api.py（契约可复用 083 API）。

## 决策
D1 默认关闭，部署容器用 HARNESS_UI_ENABLED=true 验证；避免影响既有批次与单测。
D2 批次 harness runner 使用独立 Playwright 浏览器（与 083 相同），不复用 MCP manager；简单可靠，后续可复用。
D3 失败的"业务失败"不回退 OTA，避免同用例执行两次；仅基础设施异常回退。
D4 步骤日志按 node 顺序构造，screenshot_path 取 evidence 相对路径；失败分类沿用 save_run_results 既有 triage。
D5 自愈写回沿用 081 的元素库写回策略（新候选首、旧链降级、source=ai_heal）。
