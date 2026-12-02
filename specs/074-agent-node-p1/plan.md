# Implementation Plan: 客户端执行节点 P1

**Branch**: `074-agent-node-p1` | **Spec**: [spec.md](./spec.md)

## Summary

三块独立但共享 Agent 协议扩展：

1. **网络档位**：批次级 `network_profile` → RunBatch 落库 → orchestrator 传给每条 UI 执行 → 本地 MCP 管理器按档位设置 network state / route / 延迟；用例间幂等重建，批次结束清理。
2. **实时查看/接管**：复用已有 `GET_SCREENSHOT` 消息拉取当前页面；新增 `LIVE_INPUT` 消息 + 管理端 REST + 前端弹窗轮询/坐标点击/文本/按键。
3. **自升级**：服务端只读版本接口 + 客户端 updater（版本比较/下载/SHA256/暂存/可选应用）。

## Technical Context

- Python 3.11 + FastAPI + SQLAlchemy async；Agent 走 WebSocket JSON 协议（`agent/models.py::WSMessageType` 两端共用）。
- 浏览器控制统一走 `PlaywrightMCPManager.call_tool` / 客户端 `_mcp_tools_call`；Playwright MCP 已启用 `--caps=vision,pdf,devtools,network,storage,testing`。
- 前端 React 18 + Arco，页面 `frontend/src/pages/agents/index.tsx`。
- 迁移方式：启动时幂等 DDL + Alembic baseline（058 起）。

## Files

| 区域 | 文件 | 变更 |
|---|---|---|
| 模型 | `app/models/batch.py` | RunBatch 加 `network_profile JSON` |
| 迁移 | `app/main.py`、`alembic/versions/074_agent_node_p1.py` | 幂等 ALTER；迁移 down=`073_...`（按实际 head） |
| API | `app/routers/testcase/execution/_schemas.py` | `NetworkRoute`, `NetworkProfile`, BatchRunRequest.network_profile |
| | `app/routers/testcase/execution/_server.py`、`_client.py` | 校验并透传，落库 |
| 执行 | `core/runner/_orchestrator.py` | `run_batch_test_cases(..., network_profile=None)`；传给 `run_test_case_via_agent`；批次结束清理 |
| | `core/network_profile.py` | `normalize_profile/apply_profile/reset_profile` |
| 协议 | `agent/models.py` | `LIVE_INPUT`, `LIVE_INPUT_RESULT` |
| 服务端 Agent | `agent/manager.py` | `get_live_screenshot(agent_id)`、`send_live_input(agent_id, payload)` |
| 客户端 | `agent/client_core.py` | `_handle_live_input`；`_apply_network_profile`（若走客户端执行时） |
| 管理接口 | `app/routers/agent_router.py` | live screenshot/input、agent-updates/latest |
| 客户端升级 | `agent/updater.py`、`agent/cli_entry.py` | 版本检查/下载/校验/暂存；启动时可选检查 |
| 前端 | `frontend/src/pages/agents/index.tsx` | 实时查看 Modal（轮询、点击、输入、按键） |
| 配置 | `app/config.py` | `network_emulation_enabled`、`agent_update_enabled`、`agent_update_base_url`、`agent_update_version`、`agent_update_sha256` |
| 测试 | `tests/unit/test_network_profile.py`、`tests/unit/test_agent_updater.py`、`tests/contract/test_agent_node_api.py` | 单测 + 契约 |

## Design Decisions

- **R1 网络档位按批次而不是用例**：一次配置整批生效，符合“弱网批次/联调批次”使用方式。
- **R2 应用时机**：每条 UI 用例执行前 by `run_test_case_via_agent` 调用 `apply_or_reset(mcp_manager, profile)`；manager 上打标记，档位相同不重复；不同则先 reset。失败只 warning。
- **R3 Mock 用 `browser_route`，延迟用 run_code 安装 catch-all 路由**：先装延迟 catch-all，再装具体 mock，Playwright 后注册优先，保证 mock 不被延迟路由吞掉。
- **R4 实时查看复用 GET_SCREENSHOT**：客户端已实现 `_handle_get_screenshot`，零协议改动即可取图；只有输入需要新消息。
- **R5 接管仅 admin**：live 接口使用 `require_admin`，避免普通用户操作共享节点浏览器。
- **R6 输入坐标**：前端按 `naturalWidth / 显示宽度` 换算成 viewport CSS 像素，调用 `browser_mouse_click_xy`。
- **R7 自升级默认关闭**：`agent_update_enabled=False` 时不请求服务端；客户端 `VT_AGENT_UPDATE_URL` 可覆盖；暂存目录 `updates/`，应用前备份。
- **R8 版本来源**：服务端从配置读出 `version/sha256/download_url`；客户端优先读 `agent_version.json`，缺失时用 `PACKED_AT.txt`/`__version__`。

## Phases

1. 网络档位（模型/配置/helper/orchestrator/API/单测）
2. 实时查看/接管（协议/manager/client/router/前端/契约）
3. 自升级（接口/updater/客户端接线/单测）
4. 真机验证、全量回归、镜像、合并推送

## Quickstart

```bash
# 网络档位
curl -X POST http://127.0.0.1:8002/api/testcases/batch-run \
  -H 'Authorization: Bearer <token>' -H 'Content-Type: application/json' \
  -d '{"project_id":47,"case_ids":[767],"network_profile":{"latency_ms":800,"routes":[{"pattern":"**/health","status":200,"body":"{\"status\":\"ok\"}","content_type":"application/json"}]}}'

# 实时查看
curl -s http://127.0.0.1:8002/api/agents/shard-a/live/screenshot -H 'Authorization: Bearer <admin>'
curl -X POST http://127.0.0.1:8002/api/agents/shard-a/live/input -H ... -d '{"action":"click_xy","x":100,"y":200}'

# 升级信息
curl -s http://127.0.0.1:8002/api/agent-updates/latest
```
