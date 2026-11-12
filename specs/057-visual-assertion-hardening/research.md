# Research: 057

## R1 diff 图存哪里
存 current 图同目录 `visual_diff.png`（reports 卷内，随报告保留）；DB 只存相对路径。对比时若尺寸不同先缩放 current 到 baseline 尺寸，diff 图与基线同尺寸。

## R2 项目阈值
`projects.visual_diff_threshold` 可空；`resolve_threshold` 读项目值，非法/空回退 `settings.visual_diff_threshold`。范围 0.0001–1，0 视为关闭（跳过比较）。

## R3 基线管理
列表按 project_id + case join 用例名；删除需项目权限；删除文件失败只记 warning，仍删行。

## R4 断言 selector 捕获
`POST /assertions` 未传 selector 时，从 session 事件倒序找最近 click/input/select 的 selector；target_name 用其 text/name/placeholder，仍为空再用 description/expected。显式传入优先。

## R5 assert_visible 执行
MCP 无原生 visibility 工具；用 `browser_evaluate` 注入 JS：selector 优先，否则按可见文本过滤；`getComputedStyle` 判断 display/visibility/opacity 与 getBoundingClientRect；失败 throw new Error，让工具调用报错进入失败路径。`structured_to_intent` 不再把 assert_visible 改成 assert_text。

## R6 兼容
`assert_visible` 仅在 selector 或 target_name 存在时走 evaluate；否则回退原 assert_text 行为，避免旧用例回归。
