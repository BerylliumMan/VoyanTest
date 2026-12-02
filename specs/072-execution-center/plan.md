# 072 Plan
## 前端
- 新增 `frontend/src/utils/globalProject.ts`：get/set/hook（监听 CustomEvent）。
- 新增 `frontend/src/pages/execution_center/index.tsx`：KPI + 运行批次表 + 最近批次 + 自动刷新。
- routes.ts：系统「执行与质量」children 首位加 `execution_center`；locale/icon 补齐。
- 现有页面接入：testcases、api_test/overview、plans、gen、ui_pages、test_data。
- 4 个 Tabs 组件：`history.push(path + location.search)`。
## 无后端改动
复用 `/api/metrics`、`/api/nodes`、`/api/reports/batches`、`/api/reports/batches/{id}/{pause,resume,stop,rerun-failed}`。
