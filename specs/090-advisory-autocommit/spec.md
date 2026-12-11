# 090 Advisory 锁连接 AUTOCOMMIT

## 问题
089 验证后发现：调度器 leader（`pg_try_advisory_lock(918273645)`）与 BrowserPool 项目锁
（`pg_try_advisory_lock(hashtext('browser:project:owner'))`）的连接长期处于
`idle in transaction`。advisory lock 是会话级锁，不需要事务；长事务占连接、干扰
pg_stat_activity 观察与运维（vacuum/DDL 场景）。

## 需求
- FR-001 调度器 leader 连接获取 advisory lock 前设置 `AUTOCOMMIT`。
- FR-002 BrowserPool 项目 advisory 锁连接同样设置 `AUTOCOMMIT`。
- FR-003 设置失败（非 PG 驱动）仅 debug 日志，不中断锁逻辑。
- FR-004 锁语义不变：连接断开自动释放、unlock 仍生效、单实例/SQLite 行为不变。

## 验收
- 真机 `pg_stat_activity` 中应用连接不再出现 `idle in transaction`（除瞬时 SQL）。
- 调度器仍只有 leader 装载任务；浏览器项目锁仍串行同 (project, owner)。
- 单测/全量回归通过，镜像部署健康。
