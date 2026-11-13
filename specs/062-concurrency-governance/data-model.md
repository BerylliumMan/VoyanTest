# Data Model

## worker_heartbeats
| 列 | 类型 | 说明 |
|---|---|---|
| worker_id | VARCHAR(64) PK | 进程唯一 ID |
| hostname | VARCHAR(128) | 主机 |
| pid | INTEGER | 进程号 |
| started_at | TIMESTAMPTZ | 启动时间 |
| heartbeat_at | TIMESTAMPTZ | 最后心跳 |
| meta | JSONB | 版本/能力 |

索引：`ix_worker_heartbeats_heartbeat_at`。

## execution_controls
| 列 | 类型 | 说明 |
|---|---|---|
| batch_id | INTEGER PK | 批次 |
| state | VARCHAR(16) | running/paused/stopped |
| owner_worker_id | VARCHAR(64) NULL | 最后操作 worker |
| updated_at | TIMESTAMPTZ | |

## jobs
| 列 | 类型 | 说明 |
|---|---|---|
| id | BIGSERIAL PK | |
| kind | VARCHAR(32) | batch_run/gen/... |
| payload | JSONB | 参数 |
| status | VARCHAR(16) | queued/running/succeeded/failed/cancelled |
| priority | INTEGER default 0 | |
| owner_worker_id | VARCHAR(64) NULL | |
| lease_expires_at | TIMESTAMPTZ NULL | |
| attempts | INTEGER default 0 | |
| max_attempts | INTEGER default 3 | |
| created_at/updated_at | TIMESTAMPTZ | |
| last_error | TEXT | |

索引：`ix_jobs_claim (status, priority DESC, id)`、`ix_jobs_lease (status, lease_expires_at)`。

## 新增列
- `run_batches.owner_worker_id VARCHAR(64) NULL`
- `test_runs.owner_worker_id VARCHAR(64) NULL`
- 索引：`ix_run_batches_owner_status (owner_worker_id, status)`、`ix_test_runs_owner_status (owner_worker_id, status)`。

## 配置
- db_pool_size=20, db_max_overflow=20, db_pool_timeout=10
- max_active_batches=20, max_active_ui_batches=6
- worker_heartbeat_sec=10, worker_lease_sec=40
- queue_enabled=false
- metrics_enabled=true
