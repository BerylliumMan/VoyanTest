# Contract: 并行执行与自动分片

## POST /api/testcases/batch-run

新增可选字段（其余不变）：

```json
{
  "case_ids": [1, 2, 3],
  "environment_id": 1,
  "concurrency": 4,
  "shard_agents": false,
  "shard_count": 2,
  "agent_names": ["office-01", "office-02"]
}
```

- `concurrency`：1–32，缺省用服务端配置；非法返回 422。
- `shard_agents=true` 时按 `agent_names`（缺省=全部在线客户端）分片；`shard_count` 缺省=客户端数。
- 响应：`{"batch_id": 680, "total": 8, "started": 8, "status": "running", "parallelism": 4, "shards": [...]}`。

错误：

| 场景 | 状态码 | detail |
|---|---|---|
| concurrency 越界 | 422 | `concurrency 必须在 1–32` |
| shard_agents 但无在线客户端 | 409 | `没有在线客户端可用于分片` |
| shard_count > 可用客户端数 | 400 | `分片数不能大于在线客户端数` |

## GET /api/reports/batches/{batch_id}

响应新增（只读）：

```json
{
  "parallelism": 4,
  "shard_count": 2,
  "runs": [
    {"id": 1, "worker_label": "server:0", "shard_index": 0, "failure_kind": "env"}
  ]
}
```

## 行为契约

1. 停止：`POST /api/reports/batches/{id}/stop` 后不再有新用例启动；运行中的用例最多在当前步骤结束。
2. 暂停：并发模式下暂停仅阻止新用例启动，不打断运行中的用例。
3. 统计：passed/failed/cancelled 计数与串行一致；分片场景以父批次聚合。
4. 兼容：未传新字段时，UI 批次行为与 050 完全一致。
