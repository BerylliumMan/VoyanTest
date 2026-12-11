# 089 Harness 长等待释放批次数据库连接

## 问题
批次 UI 走 Harness 后，审批等待/长工具调用期间批次 DB session 处于 idle-in-transaction。
088 已避免阻塞启动，但长事务仍占用连接、阻碍 DDL 与迁移，也拉高连接池压力。

## 需求
- FR-001 Harness 执行前释放批次 DB 连接（commit），执行期间不持事务。
- FR-002 异常回滚兜底，不影响执行。
- FR-003 依赖 `expire_on_commit=False`，已加载对象仍可读。
- FR-004 不改变 Harness 结果/日志/产物；OTA 回退路径不受影响。

## 验收
- 单测验证 commit 发生在 runner.run 之前。
- 真机审批等待时 pg_stat_activity 中该批次连接不再 idle-in-transaction；批准后批次通过。
- 全量单测通过，镜像部署健康。
