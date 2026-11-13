# Data Model

## 内存态
- `AnalysisSession.user_id: int | None`
- `AnalysisSession.project_id: int | None`
- `BrowserPool._instances: dict[tuple[int,int], manager]`
- `BrowserPool._project_locks: dict[tuple[int,int], asyncio.Lock]`
- `recording._recording_managers: dict[int, manager]`
- `recording._recording_tasks: dict[int, asyncio.Task]`

## 持久化
无新增表/列。沿用：
- `gen_sessions.user_id`（归属回退查询）
- `run_batches.triggered_by`（用户名展示）
