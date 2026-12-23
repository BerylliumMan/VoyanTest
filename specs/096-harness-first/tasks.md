# 096 Tasks

- [x] T001 立项与方案确认：用户选择「全量 Harness-first」「P0 先行」「沿用现有模型」。
- [x] T002 后端：`test-engineer` 内置 profile + 提示词；启动幂等同步。
- [x] T003 后端：模型调用重试（连接/429/5xx 最多 2 次）。
- [x] T004 后端：`platform_get_case` 展开 `api_spec.steps`。
- [x] T005 后端：`decide_approval` 同步文件审批修复；`inline` 产物下载。
- [x] T006 后端：会话结束自动生成 `report.md`；截图归档清理源文件。
- [x] T007 后端：Playwright MCP 系统 Chrome 回退。
- [x] T008 前端：`/harness` 工作台页面与样式（任务历史/时间线/审批/证据/报告）。
- [x] T009 前端：路由、登录后跳转、菜单/图标/i18n。
- [x] T010 单测：`tests/unit/test_harness_096.py`（4 条）。
- [x] T011 真机 A：登录流程任务（浏览器工具 + 截图 + 报告）。
- [x] T012 真机 B：平台用例 805 审批 + 执行 + 批次 + 重试 + 报告。
- [x] T013 全量单测、前端构建、镜像构建与 Docker 8002 部署验证。
- [x] T014 桌面客户端 096 重新打包（新引擎 + 新前端）。
- [x] T015 文档/截图落盘、提交、推送 local + GitHub。
