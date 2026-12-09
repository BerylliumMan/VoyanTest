# 081 实现计划

## 技术要点
- 新增 `core/element_resolver.py`：候选链→DOM 唯一可见元素解析（browser_evaluate JS），临时 `data-vt-resolved` 选择器；`clear_resolved()`。
- 新增 `app/services/locator_heal.py`：加载元素、候选链重试、快照+LLM 生成候选、真实页面验证、写回（主定位更换、旧链降级、来源标记）；供 ToolRegistry 调用。
- `core/agent_runner/runner.py`：
  - ToolRegistry.execute 支持 `element_id`/`locator_chain` 入参；
  - 解析后替换 selector，复用 079 预检；
  - 失败且开启自愈时调用 locator_heal，成功后重试一次。
- `core/runner/_orchestrator.py::run_test_case_via_agent`：从 structured_step 收集 element_id/locator_chain，注入 goal 提示（“步骤 N 绑定元素：name (element_id=X)”），不改变未绑定行为。
- 录制/生成 `save_as_case` 与生成导入：复用 `element_library.sync_from_case`/`attach_elements_to_case`；新增 `POST /api/elements/sync-project/{project_id}` 批量同步。
- 配置：`locator_mainpath_enabled=True`、`locator_auto_heal_enabled=True`。
- 测试：unit（resolver/自愈/ToolRegistry/绑定注入）、contract（批量同步）、真机页面。

## 分阶段
1. resolver + ToolRegistry 入参 + 单测。
2. locator_heal + 写回 + 重试 + 单测。
3. OTA 绑定提示注入 + 保存/导入同步 + 批量同步接口。
4. 回归、镜像、真机、提交合并。
