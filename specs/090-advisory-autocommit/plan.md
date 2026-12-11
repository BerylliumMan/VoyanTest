# 090 Plan
- `app/scheduler.py::_acquire_leader`：engine.connect 后 `await conn.execution_options(isolation_level="AUTOCOMMIT")`，再 try_advisory_lock。
- `core/browser_pool.py::_acquire_pg_lock`：同样设置 AUTOCOMMIT 后循环 try_advisory_lock；释放逻辑不变（AUTOCOMMIT 下 pg_advisory_unlock 仍有效）。
- 测试：fake engine/conn 断言 execution_options 在 scalar 前调用；真机检查 pg_stat_activity + 调度/浏览器锁行为。
