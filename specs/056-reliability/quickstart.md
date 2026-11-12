# Quickstart: P0 可靠性

## 1. 验证录制

```bash
# 登录后
curl -s -X POST localhost:8002/api/recordings/start \
  -H "Content-Type: application/json" -b cookies.txt \
  -d '{"url":"http://172.17.0.1:8898/"}'
sleep 3
curl -s localhost:8002/api/recordings/<sid>/events -b cookies.txt | jq '.[].event_type'
# 期望包含 navigate
curl -s -X POST localhost:8002/api/recordings/<sid>/stop -b cookies.txt
```

## 2. 验证恢复

```sql
-- 造数
UPDATE run_batches SET status='running', finished_at=NULL WHERE id=<id>;
UPDATE test_runs SET status='running', end_time=NULL WHERE batch_id=<id>;
```
```bash
docker restart voyantest && sleep 30
docker exec voyantest python -c "...查询 running 计数..."
```
期望 0；批次详情 failure_reason=服务重启，执行被中断。

## 3. CI

本地：
```bash
venv/bin/python -m pytest tests/contract -q --no-cov
```
CI 文件 backend job 中应有 `Run contract tests` 步骤。
