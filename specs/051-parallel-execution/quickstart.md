# Quickstart: 并行执行

## 验证 API 并发

```bash
# 8 条 API 用例，并发 4
curl -s -X POST http://127.0.0.1:8002/api/testcases/batch-run \
  -H 'Content-Type: application/json' -b cookies.txt \
  -d '{"case_ids":[1,2,3,4,5,6,7,8],"concurrency":4}'
```

预期：批次 `parallelism=4`；8 条全部完成，报告顺序与 `case_ids` 一致。

## 验证锁解耦

1. 启动一个 5s 的 UI 批次；
2. 立即提交纯 API 批次；
3. API 批次应在 UI 批次结束前完成。

## 验证客户端分片

1. 至少 2 个客户端 online；
2. 提交 10 条 UI 用例，`shard_agents=true`；
3. 报告 runs 中可见 `shard_index` 0/1 与 `worker_label=agent:<name>`；两个客户端各跑一半。

## 配置

```bash
BATCH_API_CONCURRENCY=4
UI_WORKERS=1            # 默认 1；>1 需评估登录态隔离
BATCH_SHARD_AGENTS=false
```

## 回归

```bash
pytest tests/unit/test_parallel_execution.py -q
pytest tests/unit -q
pytest tests/contract/test_parallel_execution_api.py -q
```
