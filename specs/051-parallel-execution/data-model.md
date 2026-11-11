# Data Model: 并行执行与自动分片

## 变更（全部可空，向后兼容）

### run_batches

| 列 | 类型 | 说明 |
|---|---|---|
| parallelism | INTEGER NULL | 本批次实际 API 并发度（UI 批次为 NULL 或 1） |
| shard_count | INTEGER NULL | 分片数（未分片为 NULL） |
| shard_plan | JSONB NULL | `{"mode":"agent","shards":[{"index":0,"agent":"A","case_ids":[...]}]}` |

DDL（启动幂等）：

```sql
ALTER TABLE run_batches ADD COLUMN IF NOT EXISTS parallelism INTEGER;
ALTER TABLE run_batches ADD COLUMN IF NOT EXISTS shard_count INTEGER;
ALTER TABLE run_batches ADD COLUMN IF NOT EXISTS shard_plan JSONB;
```

### test_runs

| 列 | 类型 | 说明 |
|---|---|---|
| worker_label | VARCHAR(64) NULL | `server:0` / `agent:<客户端名>`；串行旧数据为 NULL |
| shard_index | INTEGER NULL | 分片下标（0 起） |

```sql
ALTER TABLE test_runs ADD COLUMN IF NOT EXISTS worker_label VARCHAR(64);
ALTER TABLE test_runs ADD COLUMN IF NOT EXISTS shard_index INTEGER;
```

## 枚举/取值

- 批次状态沿用：pending/running/passed/partial/failed/cancelled。
- worker_label 前缀：`server:<slot>`、`agent:<name>`。
- 并发度范围：1–32（服务端默认 4）。

## 配置

| 键 | 默认 | 范围 | 说明 |
|---|---|---|---|
| batch_api_concurrency | 4 | 1–32 | API 批次内并发 |
| ui_workers | 1 | 1–4 | 服务端 UI worker 数（默认 1 保持现状） |
| batch_shard_agents | false | bool | 是否默认按在线客户端分片 |

## 兼容性

- 旧批次读取时 NULL 视为「串行」；
- 请求未带新参数时行为与 050 一致（API 批次并发默认开启属于行为变更，但结果口径不变，见 SC-004）。
