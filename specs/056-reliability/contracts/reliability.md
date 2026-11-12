# Contracts: P0 可靠性

## 录制

### POST /api/recordings/start

请求不变：`{url?, page_title?, agent_name?}`。

成功 200：
```json
{"session_id":"rec-...","status":"recording","url":"http://...","page_title":"","events_count":0}
```

错误：
- 503 `无可用的浏览器实例...`（创建 shared-CDP 失败）
- 500 `CDP 录制启动失败`（无 cdp_url / 解析页面失败 / ws 连接失败）
- 502 `Agent 录制启动失败: ...`

### GET /api/recordings/{session_id}/events

200：事件数组；录制启动并导航后至少 1 条 `event_type="navigate"`。

## 恢复

启动时自动执行，无 HTTP 契约；可观测：
- 日志 `已恢复 N 个中断批次、M 条中断运行`
- `GET /api/reports/batches?status=failed` 可见
- 批次详情 runs 均有 failure_reason

## CI

- backend job：`pytest tests/unit` → `pytest tests/contract` → E2E
- 核心契约集（7 个特性文件）非零退出 → job 失败
