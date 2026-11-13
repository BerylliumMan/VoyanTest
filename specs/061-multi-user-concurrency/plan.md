# Implementation Plan: 多用户并发隔离

## 技术上下文
- Python 3.11 / FastAPI / SQLAlchemy async / Playwright MCP
- 单进程 `APP_WORKERS=1`；本次不引入 Redis/队列

## 结构
- `core/browser_pool.py`：键改为 `(project_id, owner_id)`，新增 idle 回收接口
- `core/runner/_orchestrator.py`：`run_test_case(..., owner_id=None)`、`run_batch_test_cases(..., owner_id=None)`，锁与 manager 使用 owner
- `app/routers/testcase/execution/_server.py`：批跑/单跑/模块跑传 `user.id`
- `app/routers/recordings/__init__.py`：按 user 维护 manager 字典与后台任务
- `app/gen/models.py` + `app/routers/gen/*`：会话 owner 与并发上限
- `app/config.py`：`recording_max_users`、`gen_max_active_per_user`、`gen_max_active_global`、`browser_idle_timeout_sec`

## Phase
1. BrowserPool 多 owner 化 + 执行链路透传
2. 录制 per-user manager
3. 生成会话归属 + 并发上限
4. 测试（unit/contract）+ 双用户真机
5. 回归、镜像、合并

## 风险
- 浏览器数量增长：加 `recording_max_users`、idle 回收
- 同项目不同用户写同一环境变量：已有 `_ENV_WRITEBACK_LOCK` 串行写回
- 生成内存会话重启丢失：DB 已有 GenSession，本次保证归属与回退可读
