# 077 客户端界面内嵌实时接管

## 目标
在 Windows 客户端 GUI 内直接查看当前浏览器画面并人工操作，支持暂停/停止当前批次；不再依赖管理端远程弹窗。

## 用户故事
- US1 客户端内嵌画面：客户端托盘菜单「实时接管」打开窗口，每 ~1.2s 刷新截图，headless 也可用。
- US2 人工操作：点击画面 = 点击页面；文本输入、按键发送到当前页面。
- US3 暂停/停止：窗口内提供「暂停批次」「停止批次」，服务端落 `batch_controls`，跨进程生效。
- US4 安全约束：执行中的用例禁止直接操作，需先暂停（当前用例结束后空闲才能接管）。

## FR
- FR-001 协议新增 `client_control` / `client_control_result`（客户端 → 服务端）。
- FR-002 RUN_START 下发 `batch_id`，客户端记录 `active_batch_id`。
- FR-003 服务端收到 `pause` 写 control_store 暂停标记；`stop` 写停止标记、取消剩余 run、批次置 cancelled。
- FR-004 客户端提供 `live_screenshot_b64/live_click/live_type/live_press`，复用 MCP browser_run_code_unsafe。
- FR-005 GUI 新增 `agent/gui/takeover.py`，托盘菜单「实时接管」；画面按比例映射坐标。
- FR-006 窗口内显示批次状态；有活跃 run 时输入被拒绝并提示先暂停。
- FR-007 暂停只影响后续用例（当前用例执行完生效），与平台执行中心暂停语义一致。
- FR-008 不修改服务端 074 管理端远程实时查看功能。

## 验收
- 客户端控制消息可暂停/停止 running 批次；停止后批次 cancelled。
- GUI 模块可导入/编译（Windows 实机需打包后验证）。
- 单测/现有回归通过。
