# Implementation Plan: P0 可靠性

**Branch**: `056-reliability` | **Date**: 2026-11-12 | **Spec**: spec.md

## Summary

三块独立改动：
1. 录制 CDP：在 `CDPRecordingSession._attach_cdp` 支持 manager 的 HTTP `cdp_url`，解析 `/json/list` 的 page ws；录制路由确保 shared-CDP manager。
2. 崩溃恢复：新增 `app/services/recovery.py::recover_interrupted_runs`，启动时收敛 run_batches/test_runs 并同步 test_cycle。
3. CI：在 backend job 单测后增加契约测试步骤。

## Technical Context

- Python 3.11 / FastAPI / SQLAlchemy async / PostgreSQL 16
- Playwright MCP 0.0.84（stdio），shared-CDP Chromium 由 `core/playwright_manager.py` 拉起
- 测试：pytest unit（sqlite in-memory）+ contract（文件 sqlite + TestClient）
- 无新表、无新字段

## Project Structure

```text
core/cdp_session.py             # _resolve_cdp_ws、_attach_cdp manager 分支
core/playwright_manager.py      # 复用 shared_cdp（不改）
app/routers/recordings/__init__.py  # _pick_active_manager 确保 shared_cdp
app/services/recovery.py        # 新增：孤儿批次/运行恢复
app/main.py                     # startup 调用 recovery
tests/unit/test_recovery.py     # 新增
tests/unit/test_recording_cdp.py# 新增
tests/contract/test_recording_start_api.py # 新增（真实 manager 不可用则跳过）
.github/workflows/ci.yml        # contract 步骤
```

## Phase 0 — 调研（已完成）

- MCP 0.0.84 无 `browser_cdp_session`；manager 已有 shared_cdp/cdp_url。
- run_batches/test_runs 状态与计数规则见 app/crud/run.py。
- 轮次回填入口 `app/services/test_cycle.py::sync_cycle_from_batch`。

## Phase 1 — 录制 CDP

1. `_resolve_cdp_ws(http_base)`：httpx GET `/json/list` → 选 `type=page` 的 `webSocketDebuggerUrl`；无则 PUT `/json/new?url=about:blank` 再列；异常返回 None。
2. `_attach_cdp`：manager 有 `cdp_url` → 解析并 `_open_websocket`；否则尝试 legacy 工具；失败日志区分三种原因。
3. `_pick_active_manager`：池中优先 `cdp_url` 非空；否则创建 `shared_cdp=True` manager 注册 project 0。
4. 单测：mock `httpx.AsyncClient` 验证 page 选择/新建回退；验证 manager 分支调 `_open_websocket`。
5. 真机：start → 等待 navigate → events；stop。

## Phase 2 — 崩溃恢复

1. `recover_interrupted_runs(db=None)`：查询 running batches；逐批标记 failed、finished_at、计数回填；查询 pending/running runs 标记 failed。
2. 对 test_cycle 批次调用 `sync_cycle_from_batch`；异常捕获记 warning。
3. 返回值 `{batches, runs, cycles}` 便于日志/测试。
4. `app/main.py` 启动序列在 agent_run 恢复后调用；异常不阻塞。
5. 单测：3 种状态组合 + 幂等 + 轮次回填。
6. 真机：DB 造 running 行 → docker restart → 查询归零。

## Phase 3 — CI

1. backend job 在 unit 后新增 `Run contract tests`（`pytest tests/contract -q --no-cov`）。
2. 确认 job 依赖顺序；失败即停。

## Phase 4 — 回归发布

1. 全量单测 + 契约；前端无改动。
2. 镜像 voyantest:056，容器验证录制与恢复。
3. 提交、合并 master、push local。

## Complexity

| 项 | 复杂度 | 说明 |
|---|---|---|
| CDP 解析 | 中 | 异步 HTTP + ws target 选择 |
| 恢复 | 中 | 状态收敛 + 轮次联动 |
| CI | 低 | yaml 单步 |
