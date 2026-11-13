# Contracts

## 执行
`POST /api/testcases/batch-run`、`POST /api/testcases/{id}/run` 行为变化：
- 当前登录用户参与浏览器池键 `(project_id, user_id)`
- 不同用户同项目 UI 批次可并行；同用户串行
- 响应/报告字段不变

## 录制
`POST /api/recordings/start`
- 每用户独立浏览器；全局并发超过 `recording_max_users` → 429 `录制并发已达上限`
- 其他用户录制不影响本用户

## 生成
`GET /api/gen/status/{id}`、`GET /api/gen/preview/{id}`、`POST /api/gen/import`、`POST /api/gen/cancel/{id}`：
- 非本人（且非 admin）→ 404 `Session not found`
- 上传超过每用户/全局上限 → 429 `生成并发已达上限，请稍后重试`

## 配置
`recording_max_users=8`、`gen_max_active_per_user=2`、`gen_max_active_global=8`、`browser_idle_timeout_sec=1800`
