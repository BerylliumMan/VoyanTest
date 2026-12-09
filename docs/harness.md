# Harness 执行内核（083）

## 定位
独立的单用例执行引擎，为后续“统一执行内核”做骨架。v1 只覆盖 UI 用例，通过 REST 触发；不改变批次/OTA 主路径。

## 结构
- `core/harness/context.py`：RunContext（run_id/用例/环境/变量/策略/状态/产物目录）。
- `core/harness/graph.py`：StepGraph 编译与检查点（JSON 原子写）。
- `core/harness/tools.py`：工具层（goto/click/fill/press/select/hover/wait/assert_*/screenshot），元素解析优先级 locator_chain→playwright_locator→selector→文本，要求唯一可见。
- `core/harness/runner.py`：状态机、最大步数/超时策略、失败截图、每步检查点、resume。
- `core/harness/trace.py`：JSONL 轨迹（run/step/tool_call/observation）。
- `app/routers/harness_router.py`：REST 接口。

## API
- `POST /api/harness/runs` `{case_id, environment_id?, headless?, max_steps?}`
- `GET /api/harness/runs/{run_id}` 状态与步骤
- `GET /api/harness/runs/{run_id}/trace?limit=`
- `POST /api/harness/runs/{run_id}/stop`
- `POST /api/harness/runs/{run_id}/resume`（FAILED/STOPPED 且存在检查点）
- `GET /api/harness/tools`

## 产物
`data/harness/{run_id}/`：`checkpoint.json`、`trace.jsonl`、`summary.json`、`screenshots/`。

## 限制
- v1 仅服务端本地 Playwright；未接客户端/队列/分片。
- resume 重建浏览器并重放已完成的前置 goto，再继续剩余步骤；不恢复页面交互上下文。
- 元素自愈（AI 候选写回）暂未接入 harness，沿用元素库当前链；后续 084 接入。
