# 079 执行前元素唯一性预检

## 目标
UI 自动化在操作元素前必须确认「页面上恰好有一个可见的匹配元素」，否则不执行并给出可读诊断，避免点错元素或静默失败。

## 用户故事
- US1 唯一匹配才操作：click/double_click/right_click/fill/select/hover/check/upload/drop 在 CSS 选择器下先探测 `count` 与 `visible`，恰好 1 个可见才下发。
- US2 可读诊断：0 匹配、多匹配、不可见分别返回明确中文错误，包含选择器与匹配数。
- US3 快照 ref 跳过：`e12`/`f1e2` 由 MCP 快照保证唯一，不额外探测。
- US4 开关回滚：`STRICT_ELEMENT_ACTION=false` 恢复旧行为。

## 非目标
- 录制端语义 locator 生成（后续单独实现）。
- 修改 MCP 自身定位逻辑。

## 验收
- 单元：唯一→执行；0/多/不可见→拦截且不调用 MCP；ref→跳过；开关关闭→跳过。6 passed。
- 全量单测全绿；镜像 079 部署健康。
