# 089 Plan
- `core/runner/_orchestrator._run_harness_case_in_batch`：环境查询完成后、创建 RunContext 前 `await db.commit()`（异常 warning + rollback）。
- 数据库 session 工厂已 `expire_on_commit=False`，无需改其它调用方。
- 测试：fake DB 断言事件顺序 commit→run；真机审批等待查 pg_stat_activity。
