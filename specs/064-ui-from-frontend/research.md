# 064 调研与决策

## R1 路由解析：Python 还是 Node？

运行镜像有 Node 20，但没有 TypeScript/acorn；前端构建阶段的 `typescript@4.9.5` 未进运行镜像。引入 TS AST 需要把 ~10MB 的 `typescript.js` 带入镜像并维护版本，收益主要在复杂表达式。

决定：MVP 用纯 Python 正则 + 结构提取，覆盖静态路由；无法解析时返回 warnings 并保留手工维护入口。后续若误报/漏报高，再引入 `typescript` vendored parser。

## R2 为什么独立前端绑定表

063 的 `code_repo_bindings` 有 `uq_code_repo_binding_project`，且同步管线是后端接口提取专用。直接加 `repo_kind` 需改唯一约束、所有绑定查询与前端面板，回归面大。

决定：新增 `frontend_repo_bindings`，字段裁剪（repo_url/branch/auth_type/auth_secret/source_root/sync_mode/last_commit）。认证复用 `core.git_sync.RepoAuth`，密钥用 `app.security.encryption` 加密。

## R3 路由匹配与 URL 生成

- 环境 `base_url` 作为 origin；`urljoin(base_url + "/", route.lstrip("/"))`。
- 路由是 `/` 时直接用 origin。
- `:id`/`*`/`/*` 标记 dynamic，MVP 不采集；后续支持样例 URL。
- 只接受以 `/` 开头的路由；忽略 `http://`、`#`、`*`。

## R4 登录与采集

复用 `page_inventory` 现有 cookies/固化 init 逻辑，但改为登录一次、复用同一个 BrowserContext 顺序访问多页。每页：

1. `goto`，`domcontentloaded`，等待 800ms；
2. 取 `title()`、最终 URL；
3. `_collect_rows` 取控件；
4. 截图（失败不阻断）；
5. 关闭单页超时 15s。

只读页面；不点击、不填表。总页数上限 30，总时长 180s。

## R5 控件清单存储

`elements` 存 `[{role,name}]`，最多 120 条；去重按 `role|name`。生成时把 `role | name` 每行一个放入 prompt。校验按 name 集合匹配，忽略大小写与多余空白。

## R6 生成与校验

每个页面构造成一个 `FunctionalPoint`（name=页面名，description 带 route/URL/页面标题/控件清单/截图说明），调用 `generate_test_cases_for_fps`，`min_tcs_per_item=1`。项目描述追加约束：

- 只使用清单中的控件；
- goto 使用给定 URL；
- 每页最多 2 条；
- 不编造业务规则，优先主路径/空态/校验。

生成后执行 `validate_ui_cases`：

- 提取每个 `structured_steps`；goto 的 target/value 必须包含页面路由或完整 URL；
- 其它步骤 target_name 必须命中控件 name（允许 `【...】` 包裹）；
- 不含结构化步骤的用例丢弃；
- 违规原因写入 warnings，违规用例不进入预览。

## R7 预览与导入

生成可能耗时且结果需要人工筛选，落库 `ui_generation_sessions`（cases JSON），导入按 `gen_case_id` 选择。导入复用 `app.gen.adapter.import_test_cases`，`case_kind="ui"`；成功后写 `ui_page_case_links`。

## R8 权限

所有接口 `_ensure_project_access`；绑定/生成/导入写审计日志。前端页面只对 admin 或 project_ids 含该项目可见（沿用现有项目选择器）。

## R9 与 065 的边界

064 不做代码变更→用例选择；但数据模型保留 `last_seen_commit` 与 `ui_page_case_links`，065 可直接使用。
