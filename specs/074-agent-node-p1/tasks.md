# Tasks: 客户端执行节点 P1

**Branch**: `074-agent-node-p1` | **Spec**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md)

## Phase 1 网络档位

- [x] T001 `app/config.py` 加 `network_emulation_enabled=True`
- [x] T002 `app/models/batch.py::RunBatch` 加 `network_profile JSON`；`app/main.py` 幂等 ALTER；`alembic/versions/074_agent_node_p1.py`
- [x] T003 新增 `core/network_profile.py`：`normalize_profile`、`apply_profile(manager, profile)`、`reset_profile(manager)`、`apply_or_reset`
- [x] T004 `_schemas.py` 加 `NetworkRoute`/`NetworkProfile`；BatchRunRequest/客户端批次 schema 加 `network_profile`，越界 422
- [x] T005 `_server.py`/`_client.py` 校验、落库、传 `run_batch_test_cases(network_profile=...)`
- [x] T006 `core/runner/_orchestrator.py` 增加参数并透传到 `run_test_case_via_agent(..., network_profile=...)`；每条 UI 用例前调用 apply_or_reset；批次 finally reset
- [x] T007 报告批次详情回显 network_profile
- [x] T008 `tests/unit/test_network_profile.py`（normalize 校验、apply 调用顺序、reset）

## Phase 2 实时查看与接管

- [x] T009 `agent/models.py` 加 `LIVE_INPUT`/`LIVE_INPUT_RESULT`
- [x] T010 `agent/manager.py` 加 `get_live_screenshot(agent_id)`、`send_live_input(agent_id, payload)`
- [x] T011 `agent/client_core.py` 处理 LIVE_INPUT：click_xy / type_text / press_key，回 LIVE_INPUT_RESULT
- [x] T012 `app/routers/agent_router.py` 加 `GET /api/agents/{name}/live/screenshot`（base64）、`POST /live/input`（admin）
- [x] T013 前端 `frontend/src/pages/agents/index.tsx` 加「实时查看」Modal：2s 轮询、点击、文本、按键
- [x] T014 `tests/contract/test_agent_node_api.py`：截图 404/200、input 422/403、离线 agent

## Phase 3 自升级

- [x] T015 `GET /api/agent-updates/latest`（配置 version/download_url/sha256/notes）
- [x] T016 新增 `agent/updater.py`：读版本、比较、下载、SHA256、暂存、dry_run、apply_on_restart
- [x] T017 `agent/cli_entry.py` 启动时可选检查（默认关闭）+ `--check-update`/`--apply-update`
- [x] T018 `tests/unit/test_agent_updater.py`：版本比较、sha 不匹配、dry_run

## Phase 4 验证与发布

- [x] T019 全量单测 + 核心契约
- [x] T020 真机：网络档位 mock/离线、实时截图/点击、升级接口
- [x] T021 镜像 `voyantest:074`、合并 master、push local、更新发布包
