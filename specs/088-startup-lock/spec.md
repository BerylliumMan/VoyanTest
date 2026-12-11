# 088 启动 DDL 锁等待保护

## 问题
087 真机发现：worker 批次执行（Harness 审批等待）期间持有数据库事务；重启 API 时启动 DDL 需要 ACCESS EXCLUSIVE 锁，被长时间阻塞，导致 API 启动挂起（实测停 worker 才恢复）。

## 需求
- FR-001 启动 DDL 每条语句设置 `lock_timeout=3s`、`statement_timeout=15s`。
- FR-002 拿不到锁/超时 → 跳过该语句并 warning（区分普通失败），不阻塞启动。
- FR-003 非 PostgreSQL（sqlite）忽略 SET 失败，保持原行为。
- FR-004 不改变字段迁移语义：可正常迁移时照旧执行；跳过时提示用 alembic 校验。
- FR-005 批次执行长事务本身不在本 spec 修改（后续可做会话释放），先消除“重启挂死”运行风险。

## 验收
- 模拟长事务锁表时重启 API：服务在超时上限内启动完成，日志出现“锁等待超时被跳过”，health 200。
- 无锁时 DDL 正常执行，全量单测通过，镜像部署健康。
