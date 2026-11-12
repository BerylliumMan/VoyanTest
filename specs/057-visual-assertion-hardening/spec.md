# Feature Specification: P1 视觉回归闭环与断言增强

**Feature Branch**: `057-visual-assertion-hardening`
**Created**: 2026-11-12
**Status**: Draft
**Input**: 用户「先做P0P1，走spec」；P1 中视觉回归只有 ratio、无 diff 图/基线管理/项目阈值，断言目标靠描述猜。

## 背景

054 已实现：基线按用例唯一、最终截图对比、`test_runs.visual_diff` 写 ratio/passed。缺口：差异图不落盘、基线只能建不能管、阈值只能全局、录制断言不携带元素定位信息。

## User Scenarios & Testing

### User Story 1 - 差异可视化 (Priority: P1)

用户打开失败 run 的视觉差异，能看到 diff 图（红/高亮变化区域），而不是只看到一个百分比。

**Independent Test**: 建立基线→改页面→跑用例→GET `/api/visual/runs/{run_id}/diff` 返回 image/png；`visual_diff.diff_image_path` 非空。

### User Story 2 - 基线管理 (Priority: P1)

用户按项目列出视觉基线，删除过期基线；删除后用例下次运行不再比较。

**Independent Test**: GET 列表→DELETE→GET 列表少一条；404 只对不存在 id。

### User Story 3 - 项目级阈值 (Priority: P1)

不同项目可设置不同差异阈值；未设置时使用全局默认 0.02。

**Independent Test**: PUT 项目阈值 0.1→同一 6% 差异 run 的 passed=true；改回 0.01→passed=false。

### User Story 4 - 断言元素定位 (Priority: P1)

录制时添加「元素可见」断言，自动带最近一次点击的 CSS selector 与可访问名；转换出的 `assert_visible` 步骤携带 selector，执行端按元素可见性判定，而不是把描述当文本。

**Independent Test**: 录制点击后 POST assertion（无 selector）→事件带 selector；convert 的 assert_visible.selector 非空；构造不可见元素用例执行失败、可见元素通过。

## Requirements

- FR-001 视觉比较生成 diff 图，保存在 current 图同目录 `visual_diff.png`；尺寸不同时先缩放到基线尺寸。
- FR-002 `visual_diff` 增加 `diff_image_path`；GET `/api/visual/runs/{run_id}/diff` 流式返回 PNG，不存在 404。
- FR-003 GET `/api/visual/baselines?project_id=` 返回基线列表（case_id/case_name/image_url/width/height/created_at）；DELETE `/api/visual/baselines/{id}` 删除文件与行，项目权限校验。
- FR-004 projects 增加 `visual_diff_threshold FLOAT NULL`（0.0001–1）；服务优先项目阈值，回退全局。
- FR-005 PUT `/api/visual/projects/{project_id}/threshold` 设置/清空阈值，仅项目可写用户。
- FR-006 录制断言请求 selector 可选；未提供时后端取最近 click/input 事件的 selector 与 text 作为 selector/target_name。
- FR-007 规则转换 assert_visible：selector 优先，target_name 用事件 text/name/description；`assert_visible` 不再降级为 assert_text。
- FR-008 执行端 `assert_visible` 映射 `browser_evaluate`：按 selector 或文本查找元素，元素不存在/不可见时抛错；错误计入失败。
- FR-009 前端报告展示 diff 图入口；新增视觉基线管理页（项目选择/列表/删除）；录制断言 Modal 可显示自动捕获的 selector。
- FR-010 所有新行为可开关：`visual_diff_image_enabled` 默认 true；无基线/无图静默。

## Success Criteria

- SC-001 真机：基线→改页面→diff 图 HTTP 200 且像素非全黑。
- SC-002 项目阈值生效：6% 差异在 10% 阈值下 passed=true，在 1% 下 false。
- SC-003 基线删除后列表与文件同步消失。
- SC-004 录制断言带 selector，转换步骤 selector 透传；assert_visible 执行失败能给出元素未找到/不可见原因。
- SC-005 全量单测不低于 2196，新增测试全绿。

## Non-goals

- 逐步截图（每个 OTA 步骤截图）不在本 spec，留给 058 执行可观测性。
- 像素级 diff 忽略区域（mask）、跨浏览器基线不在本 spec。
