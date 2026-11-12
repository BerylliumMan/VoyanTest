# Research: P0 可靠性

## R1 为什么不用 browser_cdp_session

`@playwright/mcp` 0.0.84 的工具清单无 `browser_cdp_session`；README 仅有 `--cdp-endpoint` 用于连接外部浏览器。调用不存在的工具会得到 JSON-RPC 错误/空结果，`_extract_cdp_url` 返回 None，录制 500。

## R2 shared_cdp 现成能力

`PlaywrightMCPManager._start_shared_chrome_cdp` 启动 Chromium（`--remote-debugging-port=0`），从 `DevToolsActivePort` 读端口，`cdp_url=http://127.0.0.1:<port>`；MCP 通过 `--cdp-endpoint` 控制同一浏览器。因此录制所需只是把 HTTP 端点解析成页面 ws。

## R3 页面级 ws 而非 browser ws

`/json/version` 的 `webSocketDebuggerUrl` 是 browser target，启用 Page/Runtime 域会失败。`/json/list` 的 page target 才有页面域。无 page 时用 `PUT /json/new?url=about:blank`（新版 Chromium 要求 PUT）。

## R4 为什么恢复要回填计数

`_compute_batch_status` 依赖 passed/failed/cancelled/skipped 之和与 total_cases 比较；只改 status 不改计数会让报告显示 0/0 但 failed。恢复时按 runs 实际状态统计 passed/failed，total_cases 保持原值。

## R5 轮次联动

050 的 `sync_cycle_from_batch` 已处理“批次 failed → 轮次 completed、计划项 failed”。恢复后逐批调用即可；它内部有 source 链解析，异常不应影响其他批次。

## R6 单实例假设

后台执行任务在进程内 `_BG_TASKS`，没有跨实例租约。多 worker 下启动恢复会误杀其他实例正在跑的批次。当前部署固定 `APP_WORKERS=1`；在文档与 spec 中声明，不在本期引入 lease。

## R7 CI 契约的可行性

`tests/contract/conftest.py` 使用文件 sqlite（NullPool/WAL）和同步 TestClient，不依赖 PostgreSQL；CI 单测 job 已有 Python 依赖与 Playwright。新增步骤无需 service。耗时约 2–4 分钟，可接受。

## R8 恢复的幂等与失败隔离

查询条件限定 running/pending/running 且未结束；重复执行时无匹配。每条批次单独 try/except，单条失败不影响整体；返回计数用于日志。
