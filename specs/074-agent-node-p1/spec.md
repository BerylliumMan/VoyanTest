# Feature Specification: 客户端执行节点 P1

**Feature Branch**: `074-agent-node-p1`  
**Created**: 2026-12-02  
**Status**: Draft  
**Input**: 用户要求按 Spec Kit 实现 P1：网络模拟与 Mock、远程实时查看+人工接管、客户端自升级。

## User Scenarios & Testing

### User Story 1 - 网络模拟与 Mock（Priority: P1）

测试人员可以给一个 UI 批次配置网络档位：离线、固定延迟、按 URL 规则返回 Mock 响应。执行时该档位对批次内每条 UI 用例生效，用例结束后清理，不影响下一次普通执行。

**Why this priority**：弱网/接口异常/未发布接口是 Web 测试最常见的环境依赖，现在只能手工改代码或停服务。

**Independent Test**：新建一个访问本地页面的 UI 用例，批次带 `network_profile.routes` 把页面依赖的接口 mock 成固定 JSON，报告步骤通过；再以离线档执行，用例因导航失败而失败且 failure_kind=env。

**Acceptance Scenarios**：

1. **Given** 批次请求带 `network_profile={"latency_ms":500,"routes":[{"pattern":"**/api/health","status":200,"body":"{\"status\":\"ok\"}","content_type":"application/json"}]}`，**When** 执行 UI 用例，**Then** 匹配请求返回 Mock 且总耗时明显增加，执行结束后路由/CSS 状态被清理。
2. **Given** `network_profile={"offline":true}`，**When** 执行 UI 用例，**Then** 页面导航失败，run 为 failed，failure_kind=env。
3. **Given** 普通批次不带 network_profile，**When** 执行，**Then** 行为与现在完全一致。

### User Story 2 - 远程实时查看与人工接管（Priority: P1）

管理员在「客户端管理」页对在线客户端点「实时查看」，弹窗每 2 秒刷新一次浏览器截图；点击图片可以把点击发送到客户端浏览器，输入文本/按键也可以发送，用于卡住时人工处理验证码、登录、弹窗等。

**Why this priority**：远程执行失败时目前只能看日志和事后截图，无法判断页面当下状态，也无法人工解卡。

**Independent Test**：启动一个在线客户端，打开实时查看弹窗能看到当前页面；点击图片后在客户端浏览器页面发生对应点击；发送文本后页面输入框出现文字。

**Acceptance Scenarios**：

1. **Given** 客户端在线且有浏览器会话，**When** GET `/api/agents/{name}/live/screenshot`，**Then** 返回 base64 PNG。
2. **Given** 弹窗打开，**When** 点击图片坐标 (x,y)，**Then** 客户端执行真实鼠标点击。
3. **Given** 弹窗打开，**When** 输入文字并发送，**Then** 客户端在当前焦点输入。
4. **Given** 客户端离线，**When** 调用截图/输入，**Then** 返回 404 或 503，不阻塞服务。

### User Story 3 - 客户端自升级（Priority: P2）

服务端提供客户端最新版本信息（版本号、下载地址、SHA256）。客户端启动时检查版本，发现新版本可下载并校验；开启自动应用时下次启动替换本地代码并重启。

**Why this priority**：现在升级客户端要人工拷包；节点多时维护成本高。

**Independent Test**：GET `/api/agent-updates/latest` 返回版本与校验和；客户端用测试版本目录执行 `check_update` 判定可用，sha256 不匹配时拒绝；`dry_run` 不落盘。

**Acceptance Scenarios**：

1. **Given** 服务端配置了更新包，**When** 客户端检查，**Then** 返回 newer/current 与下载信息。
2. **Given** 下载内容 SHA256 不匹配，**When** 校验，**Then** 拒绝应用并记录错误。
3. **Given** 校验通过且开启自动应用，**When** 客户端重启，**Then** 使用新版本目录启动（以版本文件为准）。

## Requirements

### Functional Requirements

- **FR-001**：批次请求新增 `network_profile`，字段 `offline: bool`、`latency_ms: int 0-10000`、`routes: list`（最多 20 条，pattern 必填，status/body/content_type/delay_ms 可选）。
- **FR-002**：`run_batches` 保存 `network_profile JSON`，报告批次详情回显。
- **FR-003**：服务端 UI 执行在每条用例开始前应用档位（先清理上一次），结束时或下一条用例开始前恢复在线并清理路由。
- **FR-004**：Mock 通过 Playwright `browser_route` 实现；延迟通过 `browser_run_code_unsafe` 给页面安装延迟路由实现；离线通过 `browser_network_state_set`。
- **FR-005**：新增 WS 消息 `get_screenshot`（已有）、`live_input`/`live_input_result`；输入动作支持 `click_xy`、`type_text`、`press_key`。
- **FR-006**：新增管理端接口 `GET /api/agents/{name}/live/screenshot`、`POST /api/agents/{name}/live/input`，仅 admin。
- **FR-007**：客户端管理页新增「实时查看」弹窗，2 秒轮询截图，支持点击、输入文本、发送 Enter/Tab/Esc。
- **FR-008**：新增 `GET /api/agent-updates/latest`，返回 `{version, download_url, sha256, notes, published_at}`；可配置启用与包地址。
- **FR-009**：客户端新增 updater：版本比较、下载、SHA256 校验、暂存；`dry_run` 与 `apply_on_restart` 开关；失败不阻断 Agent 正常连接。
- **FR-010**：网络档位应用失败只记 warning，不改变用例结果；实时查看/升级均不影响现有执行协议兼容性。

### Non-Functional

- 截图接口单次超时 ≤ 30s；实时查看轮询不叠加请求。
- 网络档位仅对 UI 用例生效，API 用例忽略并记录 warning。
- 升级包下载超时 ≤ 300s，校验失败删除临时文件。
- 旧客户端/旧服务端在缺失字段时行为不变。

## Key Entities

- `RunBatch.network_profile`：JSON，可空。
- `WSMessageType.LIVE_INPUT = "live_input"`、`LIVE_INPUT_RESULT = "live_input_result"`。
- `agent_version.json`（客户端本地）：`{"version": "...", "commit": "...", "installed_at": "..."}`。

## Out of Scope

- 多实例浏览器池、能力标签调度、登录态池（后续 075）。
- 真实带宽限速（只做延迟/离线/Mock）。
- 录制视频/Trace 证据中心。
- 升级包的灰度/回滚编排（只做单机自更新）。
