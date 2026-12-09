# 083 Harness 执行内核（P0）

## 背景
VoyanTest 已有 ToolRegistry/严格定位/元素链自愈/调试器/队列/证据等能力，但执行路径以 OTA 单入口为主，缺少统一的 RunContext、StepGraph、工具调用、校验、检查点与轨迹。目标：新增 harness 内核，先跑通单用例，保留 OTA 回退。

## 用户故事
- US1 作为测试人员，我可以对单个 UI 用例发起 harness 执行，返回逐步结果、耗时、截图/日志轨迹。
- US2 执行中断后，我可以从最近检查点恢复未完成步骤。
- US3 内核工具层覆盖 navigate/click/fill/press/select/hover/wait/assert_text/assert_visible/screenshot，元素链优先。
- US4 失败步骤返回结构化诊断（动作/目标/选择器/错误/证据路径），不静默失败。
- US5 不改变现有批次/OTA 路径；harness 通过独立 API 使用，后续再切换主路径。

## 功能需求
FR-001 RunContext 持久化 run_id/用例/项目/环境/变量/策略/状态/时间/产物目录。
FR-002 StepGraph 由用例步骤编译，支持 goto/click/fill/press/select/hover/wait/assert_*。
FR-003 ToolInvoker 统一工具定义与调用，元素解析优先 locator_chain→playwright_locator→selector→文本。
FR-004 每个步骤记录 trace（start/tool_call/observation/end），失败自动截图。
FR-005 每步后写 checkpoint；resume 从检查点继续剩余步骤。
FR-006 Policy：最大步数、总超时、禁止动作、停止标志。
FR-007 REST：POST /api/harness/runs、GET /runs/{id}、GET /runs/{id}/trace、POST /runs/{id}/resume。
FR-008 权限沿用 get_user_project_filter；403/404/400/409 语义清晰。

## 非目标
- 本 spec 不迁移批处理主路径、不接客户端分片/队列、不做 RAG/子代理/审批。
- 不做新前端页面（v1 提供 API 与报告字段；UI 后续）。

## 验收
SC-001 用例 799 通过 harness API 执行完成，trace 含 3 步与截图。
SC-002 人为让第 2 步失败：状态 FAILED，checkpoint 记录 1 步完成、诊断含定位/错误。
SC-003 resume 后从未完成步骤继续（重新打开页面+必要 goto）。
SC-004 全量单测通过，现有批次/OTA 路径无回归。
