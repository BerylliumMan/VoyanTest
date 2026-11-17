# 068 GitLab 变更影响域选跑

## 目标
代码变更后只执行受影响的用例：以「影响域」连接代码路径与页面/API 路径，GitLab push webhook 自动触发批次。

## 用户故事
- US1 配置影响域：一个影响域包含代码路径 glob 与页面/API 路径 pattern（如 `src/pages/Users.tsx` ↔ `/users`），可按项目启停。
- US2 变更预览：输入变更文件列表，返回命中的影响域、受影响页面用例/API 用例及未匹配文件，不执行。
- US3 变更执行：按预览结果创建批次（source=impact）执行，支持 webhook 自动触发。
- US4 GitLab 集成：项目可配置 GitLab 项目/分支/secret；push 事件校验 token 后解析 added/modified/removed，自动走 US3。

## 匹配规则
- 代码 pattern 使用 fnmatch；以 `/` 结尾视为目录前缀。
- 页面/API pattern 使用 fnmatch 匹配 URL path，支持 `:id` 通配；不带 `*` 时为精确匹配。
- 用例推导：API 用例取 `api_spec.steps[].request.url` 的 path；UI 用例取 `structured_step.action == "goto"` 的 URL path（`value` 或 `target_name`）；功能用例不自动匹配，可手动绑定（v1 不做）。
- broad 影响域命中时执行该域关联的全部页面/API 用例；默认只执行精确匹配命中的用例。
- 未匹配文件不触发执行；预览中显式展示。

## 验收
- 预览/执行接口幂等（同一 commit 重复 webhook 不重复建批）。
- webhook token 错误 401；项目/集成不存在 404。
- 命中用例全部执行，未命中用例不执行。
- 单测覆盖路径匹配/用例推导；真机用本仓库文件模拟 push 触发。

## 非目标（v1）
- 不解析函数级调用关系；不做运行时覆盖率反向映射；不自动重试/自愈（沿用 049/052）。
