# 088 Plan
- `app/main.py` 的启动 `_ddl`：AUTOCOMMIT 连接上先 `SET lock_timeout/statement_timeout`（异常忽略，兼容 sqlite），执行 SQL。
- 捕获异常文案区分 lock/statement timeout → warning“锁等待超时被跳过”；其他异常保持原日志。
- 真机：worker 容器内用 asyncpg 开事务锁 users，重启 API 计时并检查日志/health。
- 文档：并发治理补充启动保护说明。
