# 影响域与 GitLab 变更选跑

## 概念

影响域（Impact Area）把「代码路径」和「页面/API 路径」连接起来：

```json
{
  "name": "用户模块",
  "code_patterns": ["src/pages/Users.tsx", "src/services/user/"],
  "surface_patterns": ["/users", "/api/users/*"],
  "broad": false
}
```

变更文件命中 code_patterns 后，按 surface_patterns 从用例步骤中反查受影响用例：

- API 用例：`api_spec.steps[].request.url` 的 path
- UI 用例：`structured_step.action == "goto"` 的 URL path

## 使用

1. 项目下创建影响域（可配置 broad：命中即执行该域全部页面/API 用例）
2. `POST /api/impact/preview` 传入变更文件列表，查看命中影响域/用例/未匹配文件
3. `POST /api/impact/run` 创建批次并执行（队列启用时入队；source=`impact`）

## GitLab webhook

1. `POST /api/projects/{id}/gitlab-integrations` 创建集成，保存返回的 `webhook_secret`
2. GitLab 项目 Webhook 配置 `http://<host>/api/integrations/gitlab/{id}/webhook`，Secret Token 填 `webhook_secret`，事件选 Push
3. push 后自动解析 commits 的 added/modified/removed，命中影响域则创建批次；相同 `after` commit 幂等跳过

## 限制（v1）

- 不解析函数级调用关系；共享目录建议配置 broad 或额外影响域
- 功能用例（functional）不参与自动匹配
- 未匹配文件不触发执行
