# Research

## R1 连接池耗尽根因
- `pool_size=5 + max_overflow=10 = 15`。
- `_orchestrator.py:991` 的 `batch_db` 跨整批持有；每个 API run 的 session 跨 HTTP 持有。
- 8 批 × (1+1)=16 > 15 → `QueuePool limit`。
- 修复优先级：pool 扩容 + 执行阶段释放 session；仅扩容不能解决 16+ 批。

## R2 事务与 close
- `AsyncSession.close()` 释放连接并回滚未提交事务；之后可继续使用（重新 checkout）。
- 在只读加载完成后、`run_api_case` 前 close 安全；环境写回会重新取连接。
- 编排器 `batch_db` 的写操作（mark_failed/skipped、计数）应在短 session 中完成；不要在 HTTP 等待期间持有。

## R3 录制并发失败
- 2 用户同时 start 时，两个 Chrome/MCP 均 ready，但 navigate 后 `/json/list` 无 page，`/json/new` 失败。
- 顺序 start（第二人在第一人 recording 时启动）成功。
- 结论：启动阶段存在资源/时序竞态；用全局启动锁串行化启动可规避，且不影响录制中的并发。
- 另：`_get_recording_manager` 只检查 cdp_url，死 manager 会被复用；必须健康检查 + 失败移除。

## R4 多进程状态
- 控制标志、BrowserPool、录制、生成、Agent、scheduler 均为进程内。
- 先做 P1 基础（控制表/心跳/owner/advisory lock/leader），再开多 worker；否则重启误杀。
- 任务队列用 PostgreSQL `FOR UPDATE SKIP LOCKED`，不引入 Redis。

## R5 指标
- 无 Prometheus 依赖；用纯文本 `/metrics` 输出，避免新增重型依赖。
- 连接池指标可从 engine.pool 读取（size/checkedout/overflow）。
