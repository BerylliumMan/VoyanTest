# Contracts: 057

## GET /api/visual/runs/{run_id}/diff
- 200 image/png；404 无 diff 图/无权。
- 权限：run 所属项目在用户 project_ids 或 admin。

## GET /api/visual/baselines?project_id=47
- 200 `{items:[{id,case_id,case_name,project_id,image_url,width,height,created_at}]}`
- 403 无权项目。

## DELETE /api/visual/baselines/{id}
- 204；404 不存在/无权；删除图片失败仍 204。

## PUT /api/visual/projects/{project_id}/threshold
- body `{threshold: number|null}`
- 200 `{project_id,visual_diff_threshold}`；422 越界；403 无权。

## POST /api/recordings/{session_id}/assertions
- body 新增可选 `selector`。
- 响应新增 `selector`（实际使用值，可能来自最近事件）。

## 转换步骤
- `assert_visible` 字段：action/target_name/selector/value。
