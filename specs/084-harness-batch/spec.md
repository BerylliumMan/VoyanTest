# 084 Harness 接入 UI 批次主路径（P0）

## 背景
083 已有单用例 harness 执行内核（StepGraph/工具层/检查点/Trace），但批次仍走 OTA。本 spec 在批次 UI 用例执行入口接入 harness，并补失败自愈写回，配置开关 + OTA 回退。

## 用户故事
- US1 打开 `HARNESS_UI_ENABLED=true` 后，批次中的 UI 用例优先由 harness 执行（确定性步骤、轨迹、失败截图）。
- US2 元素定位失败时，harness 自动尝试元素库当前链/LLM 候选，真实页面验证唯一可见后写回元素库并重试当前步骤。
- US3 关闭开关或 harness 初始化异常时自动回退 OTA，现有批次行为不变。
- US4 批次报告仍按原结构落库（TestRun/步骤日志/失败分类/截图证据）。

## 功能需求
FR-001 `harness_ui_enabled` 配置（默认 false），按环境变量 HARNESS_UI_ENABLED 开启。
FR-002 批次内单条 UI 用例执行：渲染步骤→编译 StepGraph→HarnessRunner；返回与 OTA 兼容的结果字典。
FR-003 排除条件：有数据集行、网络档位、设备仿真、storage_state 时走 OTA；API 用例不受影响。
FR-004 失败时保存截图与步骤日志，并写 TestRun；状态 passed/failed 与 OTA 对齐。
FR-005 自愈：步骤带 element_id 且定位失败时，先用元素库链探测，再 LLM 候选，唯一可见才写回并重试一次。
FR-006 harness 基础设施异常（启动浏览器/编译失败）→ warning 并回退 OTA；步骤业务失败不回退。
FR-007 全量单测不依赖真实浏览器；契约/真机验证覆盖开关开/关。

## 非目标
- 不改客户端分片/队列路径；不做 harness 与 compiled replay 的合并。
- 不在本 spec 做前端页面（沿用报告/调试页）。

## 验收
SC-001 开关关闭：现有批次测试全通过、行为不变。
SC-002 开关开启：真机批次（case 799）passed，报告步骤/截图来自 harness。
SC-003 自愈：元素库链损坏时批次 passed，元素库链被写回（source=ai_heal）。
SC-004 全量单测通过。
