# 075 客户端执行节点 P0

## 用户故事

- **US1 多实例浏览器池**：一个客户端进程可启动 N 个浏览器实例（默认 1），每个实例独立 Chrome/MCP、独立注册为 `<name>-<i>`，服务端按 node 归组展示容量。
- **US2 能力与资源上报 + 标签调度**：客户端注册时上报版本、标签、CPU/内存/平台/实例数；批跑可按 `agent_labels` 选择具备全部标签的在线客户端，未指定时选空闲客户端，否则 409。
- **US3 证据落盘**：每次 UI 执行保留截图、视频、console/network 证据与日志；提供 `GET /api/reports/runs/{id}/evidence` 下载证据包 zip，报告页可一键下载。
- **US4 登录态池 storage_state**：按项目保存浏览器 storage_state（cookies + localStorage），批跑可指定 `storage_state_id` 在每条 UI 用例前注入，实现免登录复用；报告回显。

## 功能需求

- FR-001 客户端 `--instances N`（1–8），每实例独立 WS 注册，名称 `<name>-<i>`，注册上报 `node_name/instance_index/instance_count`。
- FR-002 注册上报 `version/labels/resources`；`/api/agents` 返回这些字段；`/api/nodes` 按 node 聚合实例数。
- FR-003 批跑请求支持 `agent_labels`；调度过滤标签超集；无匹配 400/409；显式 `agent_name` 优先。
- FR-004 证据包接口返回 zip（manifest.json + screenshots/ + evidence/ + log），仅项目成员；无证据 404。
- FR-005 `storage_states` 表（project_id/name/data JSON/created_by）；创建支持从环境浏览器实时抓取或直接导入 JSON；列表/删除。
- FR-006 批跑支持 `storage_state_id`，落 `run_batches.storage_state_id`；每条 UI 用例前注入 cookies 与 localStorage，失败仅 warning。
- FR-007 报告批次详情回显 `storage_state_id` 与标签调度信息。
- FR-008 前端：客户端表格展示标签/版本/实例；批量执行弹窗支持标签与登录态选择；报告运行行「证据包」下载。

## 非目标

- 不做多机调度器/跨节点负载均衡；不做 HAR/Trace 协议级抓包（保留 Playwright 视频与现有 console/network 证据）。
- storage_state 仅 cookies + localStorage 注入，不处理 IndexedDB。

## 验收

- `--instances 2` 启动后 `/api/agents` 出现两个实例，`/api/nodes` 同 node 聚合。
- 标签 `--label gpu` 客户端可被 `agent_labels=["gpu"]` 选中；无匹配请求 409/400。
- UI 批次结束 `GET /runs/{id}/evidence` 返回 zip 200，含 manifest 与截图。
- 创建 storage_state 后，带 `storage_state_id` 的 UI 批次通过且注入生效（页面免登录）。
- tsc/build 通过；全量单测与核心契约不回归。
