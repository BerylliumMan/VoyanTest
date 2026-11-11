# Feature Specification: 视觉回归

**Feature Branch**: `054-visual-regression`  
**Status**: Draft

## 目标

把一次 UI 运行的最终页面截图固化为视觉基线；后续同用例运行时自动与基线做像素对比，
在报告中给出差异比例，帮助发现"断言通过但页面样式/布局被改坏"的问题。

## 用户故事

- US1（P2）：在报告里对一次 UI 运行点击「设为视觉基线」，保存最终页面截图。
- US2（P2）：后续同用例运行自动对比基线，报告展示差异比例与是否超过阈值。
- US3（P2）：阈值可配置，超阈值只提示、不改变用例通过状态（避免误伤）。

## 功能需求

- FR-001 新增 `visual_baselines` 表：case_id 唯一、project_id、image_path、image_hash、width/height、created_by。
- FR-002 `POST /api/visual/cases/{case_id}/baseline` 从指定 run（或该用例最近一次 passed 的 UI run）的最终截图建立/覆盖基线。
- FR-003 运行落库时若存在基线，自动比较该 run 的最终截图，结果写 `test_runs.visual_diff`。
- FR-004 `GET /api/visual/cases/{case_id}/baseline`、`GET /api/visual/runs/{run_id}` 返回基线与差异详情。
- FR-005 差异比例 = 像素差超过 25 灰度的比例；阈值 `visual_diff_threshold=0.02`。
- FR-006 无可比截图/基线时静默跳过，不影响执行与批次状态。
- FR-007 权限复用项目权限（get_user_project_filter），无权 403/404。

## 非目标

- 不做逐步截图对比、区域遮罩、忽略动态元素。
- 不自动更新基线。

## 成功标准

- SC-001 建立基线后，同图 run 的 visual_diff.ratio=0、passed=true。
- SC-002 明显改变的截图 ratio 超过阈值、passed=false，但用例状态不变。
- SC-003 无截图/无基线时不产生错误日志或失败。
