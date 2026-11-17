# Plan 068

## 数据模型
- `impact_areas(id, project_id, name, description, code_patterns JSON, surface_patterns JSON, broad bool, enabled bool, created_by, created_at, updated_at)`
- `gitlab_integrations(id, project_id, name, gitlab_project, branch, webhook_secret, environment_id, enabled, last_commit_sha, last_event_at, created_by, created_at, updated_at)`

## 服务
- `app/services/impact_areas.py`: `match_code_patterns`, `extract_case_surfaces`, `select_cases`, `preview_impact`, `trigger_impact`
- 执行走 `create_run_batch(source="impact", source_id=area_ids)`，queue_enabled 时入队否则后台任务；复用准入。
- webhook 去重：`gitlab_integrations.last_commit_sha` 相同则跳过。

## API
- `GET/POST /api/projects/{id}/impact-areas`、`PATCH/DELETE /api/impact-areas/{id}`
- `POST /api/impact/preview`、`POST /api/impact/run`
- `GET/POST /api/projects/{id}/gitlab-integrations`、`PATCH/DELETE /api/gitlab-integrations/{id}`
- `POST /api/gitlab-integrations/{id}/trigger`、`POST /api/integrations/gitlab/{id}/webhook`

## 测试
unit：pattern 匹配、surface 提取、预览/触发去重；contract：CRUD/预览 200、webhook 401/404/重复 commit。
