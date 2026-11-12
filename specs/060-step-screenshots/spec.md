# 060 UI 执行逐步截图

## 背景
057 视觉闭环已提供最终截图、diff 图与基线管理，但报告中的用例步骤没有逐步截图：OTA 只在失败轮或视觉开关打开时截图，`build_case_step_logs` 一律写 `screenshot_path=None`。用户无法回看每一步执行时的页面状态。

## 需求
- FR-001 `step_screenshots_enabled`（默认 true）；开启时 AgentRunner 每轮观察都请求截图并落盘 `screenshots/turn_XX_observe.png`。
- FR-002 journal 记录 `checklist_index` 时同步登记该轮截图，形成 `{步骤序号: 截图}` 映射。
- FR-003 `build_case_step_logs(..., screenshots=...)` 为已覆盖步骤挂对应截图；失败步骤无成功动作图时挂最后一张现场图。
- FR-004 通过用例仍生成 `turn_final.png`：首步无图时复用；已有步骤图时追加「最终页面截图（视觉基线）」行，不覆盖步骤图，视觉比较取最新一张（final）。
- FR-005 配置关闭时行为回到 057 之前（仅失败截图）。

## 验收
- 单测：截图映射到指定步骤、未覆盖步骤无图。
- 真机：两步骤 UI 用例报告 step1=`turn_01_observe.png`、step2=`turn_07_observe.png`、final 单独一行；baseline 建立成功（1280×720）。
- 全量单测与核心契约不回归。
