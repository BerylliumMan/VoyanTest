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

## 084 批次接入与失败自愈
- 配置 `HARNESS_UI_ENABLED=true` 时，UI 批次在 `run_test_case_via_agent` 内优先走 Harness；数据集/网络档位/设备仿真/登录态注入等场景仍走 OTA。
- 产物写入 `reports/harness_{batch}_{case}_{run}/`，同时写 `report.json` 供报告页展示步骤/耗时；失败回退 OTA（基础设施异常），业务失败保留 harness 结果。
- 失败且步骤带 `element_id` 时：元素库链 → 步骤链 → LLM 候选（页面 HTML+旧定位），候选必须真实页面唯一可见；成功后写回元素库（新候选置顶、`source=ai_heal`）并重试该步。

## 085 审批
- 配置：`HARNESS_APPROVAL_ENABLED=false`、`HARNESS_APPROVAL_TIMEOUT_S=600`、`HARNESS_APPROVAL_ACTIONS=upload,delete,submit`。
- 步骤 `structured_step.requires_approval=true` 或动作命中高风险清单时，执行到该步前进入 `WAITING_APPROVAL`，写 checkpoint/trace，等待人工决定。
- API：
  - `GET /api/harness/approvals` 待审批列表；
  - `GET /api/harness/runs/{id}/approval` 当前审批请求；
  - `POST /api/harness/runs/{id}/approve` `{approved, comment}`。
- 批准后继续执行；拒绝/超时→运行 `STOPPED`、该步 `SKIPPED`，error 为「审批被拒绝/审批超时」。
- v1 审批注册表在进程内，仅适用于 API 直接触发的 harness run；batch executor 审批需后续跨进程方案。

## 087 审批跨进程持久化
- 审批单落盘到 `HARNESS_APPROVAL_DIR`（默认 `data/harness/approvals/{run_id}.json`），API 与 worker 共享数据卷即可跨进程审批。
- runner 等待时每 0.5s 轮询文件；API 批准/拒绝写文件并唤醒同进程等待者；超时仍按拒绝处理。
- 审批单包含 case_id/case_name/project_id，审批列表不再依赖 API 进程内的运行注册表，worker 批次触发的审批也可在 UI 处理。
