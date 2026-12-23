# 096 Harness-first 工作台（P0）

## 背景

095 已把平台做成 Electron 桌面客户端（本地 FastAPI 引擎 + 服务端仅 PostgreSQL），但界面仍是传统
「项目管理/用例/报告」导航。用户明确要求：**做成 Harness 类型的软件**，以任务目标为入口，
由大模型驱动浏览器与平台工具完成测试工作，而不是只把 Web 封装进客户端。

P0 目标：在现有 Agent Harness 内核（092/093）之上交付一个可用的 Harness-first 工作台，
让「一句话目标 → Agent 理解/规划 → 真实浏览器操作 → 平台用例执行（人工审批）→ 证据与报告」
在同一个工作区内完成；Docker Web 与桌面客户端复用同一套前后端。

## 用户故事

- **US1（P0）**：测试同学打开客户端/浏览器，直接进入 Harness 工作台，用自然语言描述测试目标，
  选择角色模板（登录流程、平台用例回归、失败诊断），点击「开始测试」。
- **US2（P0）**：Agent 在真实浏览器中打开页面、读取快照、点击/输入、截图留证，并实时展示思考、
  工具调用与结果；用户可以在时间线上看到每一步。
- **US3（P0）**：Agent 需要执行平台用例时，自动发起人工审批；用户批准后执行用例、读取批次结果，
  拒绝/停止后不再执行。
- **US4（P0）**：会话结束时自动生成 `report.md`（目标、执行轨迹、证据、结论），可在工作区预览，
  截图等产物可在证据栏查看。
- **US5（P0）**：模型网络抖动时自动重试，不因一次 `Connection error` 让任务失败。
- **US6（P1）**：任务历史、队列、多 Agent 协同、知识库与学习闭环——不在 P0。

## 功能需求

- **FR-001 工作台入口**：新增 `/harness` 全屏三栏工作区；`/` 与登录成功默认跳转 `/harness`；
  原导航页面保留，通过侧栏「工作台/系统设置」入口进入。
- **FR-002 任务创建**：支持自由目标 + 三个内置模板（登录流程测试 / 平台用例回归 / 失败诊断）；
  选择项目与执行角色（`test-engineer` 等内置 profile）。
- **FR-003 真实 Agent 执行**：`test-engineer` 角色可通过 Playwright MCP 执行 `browser_goto/snapshot/
  click/fill/press/wait/screenshot`，调用平台工具 `platform_list_cases/get_case/list_environments/
  run_case/batch_status/get_run_report/list_elements`，并以 `finish` 输出结论。
- **FR-004 审批**：`platform_run_case` 走人工审批（批准/拒绝）；审批前不执行；审批结果落库并同步
  文件审批存储（跨进程等待方）。
- **FR-005 时间线**：SSE 实时刷新事件；按轮次展示思考、工具调用、工具结果、审批、错误、结论；
  失败/完成时自动滚动到结论（用户主动上翻后不打扰）。
- **FR-006 证据与报告**：截图归档到会话产物目录（不污染引擎工作目录）；会话结束自动生成
  `report.md` 产物，支持内联预览与下载；证据栏展示截图与报告。
- **FR-007 接口用例步骤**：`platform_get_case` 对 `case_kind=api` 展开 `api_spec.steps`
  （方法/URL/断言摘要），不得误报「0 步」。
- **FR-008 模型韧性**：模型调用遇到连接错误/超时（无 status）、429 或 5xx 时最多重试 2 次
  （1s、2s 退避）；4xx 不重试；重试耗尽后报错。
- **FR-009 内置角色**：新增 `test-engineer` 内置 profile，启动时幂等写入/同步；已有 `ui-executor`、
  `ui-healer` 保持不变。
- **FR-010 兼容部署**：Docker Web（8002）与桌面客户端（本地引擎）都能使用 `/harness`；
  既有 `/api/agent/*` 接口、旧导航页面与历史数据保持可用。

## 非目标（P0）

- 多 Agent 编排/并发队列、知识库/学习闭环（P1）。
- 报告 PDF/分享链接、移动端适配（P2）。
- 删除旧 Web 页面或服务端 Web 容器。

## 验收标准

- **SC-001**：浏览器任务真实完成：登录流程测试会话 `bad431ec…` 状态 `completed`，10 轮/10 工具，
  `login-flow.png` 与 `report.md` 产物齐全。
- **SC-002**：平台用例任务真实完成：项目 47 / 用例 805 / 环境 55 会话 `8865f5b4…` 状态
  `completed`，审批通过后批次 853 `passed 1/1`，生成 `env55_health_after_case805.png` 与 `report.md`。
- **SC-003**：审批拒绝/停止路径不执行工具（单元/契约覆盖）；审批同步文件无告警。
- **SC-004**：模型连接错误自动重试后任务成功（真机日志出现重试告警且最终 completed）。
- **SC-005**：新增 4 条 096 单测通过；全量 `tests/unit` 通过；`tsc --noEmit` + `npm run build` 通过。
- **SC-006**：Docker 8002 与桌面客户端均可打开 `/harness` 并登录；截图见
  `docs/screenshots/096/`。
