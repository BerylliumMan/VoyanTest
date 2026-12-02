# 071 Plan

## 技术方案
纯前端改动，无后端/数据库变更。

1. `frontend/src/routes.ts`：5 个一级分组；移除 testcases/api_test/gen 的三级子菜单；原页面改为 ignore 路由，path 保持。
2. 页内 Tabs 组件（Arco Tabs）：
   - `pages/testcases/components/CaseTabs.tsx`（functional/ui/suites）
   - `pages/api_test/components/ApiTestTabs.tsx`（overview/definitions/cases/scenarios）
   - `pages/gen/components/GenTabs.tsx`（gen/gen-history）
   - `pages/quality/components/QualityTabs.tsx`（quality/visual/impact）
   通过 `useLocation` 判断 active，`history.push` 切换。
3. `components/NavBar`：项目下拉，localStorage `global.projectId`，CustomEvent 广播。
4. `pages/dashboard`：监听事件；新增快捷操作、我的待办、失败待处理；保留趋势与最近批次。
5. locale：新增 `menu.workspace`、`menu.execution` 等。

## 风险与兼容
- 旧 URL 保留 ignore 路由 + 原 path；菜单 key 不变，权限不受影响。
- 页面组件不改内部逻辑，仅加 Tabs，回归风险低。
