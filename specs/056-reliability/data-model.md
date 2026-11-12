# Data Model: P0 可靠性

无新表、无新列，仅状态收敛。

## RunBatch

| 字段 | 恢复动作 |
|---|---|
| status | `running` → `failed` |
| finished_at | NULL → now |
| passed | 按 test_runs.status='passed' 计数回填 |
| failed | 按 test_runs.status='failed' 计数回填 |

条件：`status='running' AND finished_at IS NULL`。

## TestRun

| 字段 | 恢复动作 |
|---|---|
| status | `pending`/`running` → `failed` |
| failure_kind | NULL → `unknown` |
| failure_reason | NULL → `服务重启，执行被中断` |
| end_time | NULL → now |
| duration | 若 start_time 存在则 now-start_time |

条件：`status IN ('pending','running') AND end_time IS NULL`。

## TestCycle / TestPlanItem

不直接改；对 `run_batches.source='test_cycle'` 的批次调用
`sync_cycle_from_batch(db, batch)`：
- 批次 failed → cycle completed、finished_at=now
- 计划项按 run 状态回填 failed/blocked

## 状态图

```text
run_batch: running --restart--> failed --sync--> cycle completed --sync--> plan_item failed
test_run:  pending/running --restart--> failed(unknown, 服务重启)
```
