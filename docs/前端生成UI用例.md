# 前端代码生成 UI 用例（064）

## 流程

1. **绑定前端仓库**：项目 → 测试资产 →「UI 页面与用例」，填写仓库地址、分支、凭据（HTTPS token 或 SSH key）、源码目录。
2. **扫描路由**：纯 Python 静态扫描 React Router（JSX / createBrowserRouter 对象数组）与 Vue Router（routes 数组），落 `ui_pages`；动态路由（`:id` / `*`）标 `dynamic`，MVP 不自动采集。
3. **采集页面**：选择环境与页面，登录一次后逐页采集标题、可交互控件（role/name）与截图，写入页面清单；单次最多 30 页、单页 15s、总计 3 分钟。
4. **生成用例**：按页面把控件清单 + 环境地址送入现有 UI 生成 prompt，每页最多 2 条。
5. **真值校验**：`goto` 必须包含页面路由；交互步骤的 `target_name` 必须命中采集到的控件（归一化/包含匹配）；编造控件或无结构化步骤直接丢弃并告警。
6. **预览导入**：勾选后导入 `test_cases(case_kind=ui)`，同时写 `ui_page_case_links`；覆盖率接口返回已关联页面数。

## API

- `GET/POST /api/ui-pages/repos/{project_id}`、`PUT`、`POST /test`、`POST /sync`
- `GET /api/ui-pages?project_id=`、`GET /api/ui-pages/coverage`
- `POST /api/ui-pages/capture` `{project_id, environment_id, page_ids, force}`
- `POST /api/ui-pages/generate` `{project_id, environment_id, page_ids, requirement, max_per_page}`
- `POST /api/ui-pages/generate/{session_id}/import` `{selected_ids, module_id}`

## 限制

- 静态扫描覆盖常见写法；路由由后端配置/变量拼装时可能漏扫，可手工补 `ui_pages` 或调整源码目录。
- 登录态依赖环境 `cookies` 或项目初始化用例；没有登录态时采集结果可能停在登录页。
- 生成质量取决于页面控件清单与需求描述；业务规则、数据约束仍需人工补充断言。
- 动态路由暂不采集；公共组件变更的影响面分析留待 065。
