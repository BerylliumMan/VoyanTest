# 076 多浏览器与移动设备矩阵

## 目标
UI 批次可指定浏览器（chromium/firefox/webkit）与移动设备仿真档位；多浏览器通过前端对每个浏览器分别提交批次形成矩阵。

## 用户故事
- US1 浏览器矩阵：批量执行弹窗多选浏览器，每个浏览器创建一个独立批次，报告展示浏览器。
- US2 设备仿真：批量执行弹窗选择内置设备（iPhone 15/Pixel 7/Galaxy S9/iPad mini），每条 UI 用例执行前应用视口、DPR、mobile/touch、UA。
- US3 报告与证据：批次详情回显浏览器/设备；截图为仿真后的分辨率；证据包可下载。

## FR
- FR-001 RunBatch 新增 `browser`、`device_profile`，幂等 DDL + Alembic 076。
- FR-002 `POST /api/testcases/batch-run` 支持 `browser`（chromium/firefox/webkit，非法 422）与 `device_profile`（preset 或自定义 viewport/DPR/mobile/touch/UA，非法 422）。
- FR-003 服务端 UI 执行按业务批次浏览器覆盖环境/项目默认浏览器。
- FR-004 设备仿真通过 `browser_resize` + CDP `Emulation.setDeviceMetricsOverride/setTouchEmulationEnabled/setUserAgentOverride` 应用，失败仅告警。
- FR-005 客户端执行链路（batch-run-client）同样下发 device_profile，由客户端应用。
- FR-006 报告批次详情回显 browser/device_profile。
- FR-007 前端批量执行弹窗新增浏览器多选与设备预设；多浏览器按批次分别提交。
- FR-008 不改变 API 用例执行语义；设备/浏览器仅对 UI 用例生效。

## 验收
- 浏览器 chromium + iPhone 15 仿真批次 passed，最终截图 393×852。
- firefox 批次 passed。
- 非法 browser / device preset 返回 422。
- tsc/build 通过；单测/核心契约通过。
