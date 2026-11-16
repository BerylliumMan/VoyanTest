# 063 数据模型与契约

## 模型变更

### code_repo_bindings

| 列 | 类型 | 说明 |
|---|---|---|
| auto_generate_cases | BOOLEAN NOT NULL DEFAULT FALSE | 同步成功后自动为无用例接口生成用例 |

幂等 DDL：

```sql
ALTER TABLE code_repo_bindings
  ADD COLUMN IF NOT EXISTS auto_generate_cases BOOLEAN NOT NULL DEFAULT FALSE;
```

Alembic：`alembic/versions/063_code_api_cases.py`，down_revision 指向 062。

## 响应结构

### GET /api/api-test/repos/{project_id}/case-coverage

```json
{
  "project_id": 47,
  "total_definitions": 120,
  "covered_definitions": 80,
  "auto_generated_definitions": 26,
  "uncovered_definitions": 40,
  "coverage_ratio": 0.6667,
  "auto_cases": 54
}
```

### POST /api/api-test/repos/{project_id}/generate-cases

请求：

```json
{
  "mode": "missing",
  "max_definitions": 20,
  "max_each": 3,
  "dry_run": false,
  "engine": "rules"
}
```

响应：

```json
{
  "project_id": 47,
  "mode": "missing",
  "dry_run": false,
  "definitions_selected": 20,
  "definitions_generated": 18,
  "cases_created": 41,
  "skipped": 2,
  "errors": [],
  "truncated": false,
  "truncate_reason": null,
  "duration_ms": 850
}
```

错误：400（mode/engine 非法）、403（无项目权限）、404（未绑定仓库）。

### PATCH/PUT /api/api-test/repos/{project_id}

新增可选字段 `auto_generate_cases: bool`；响应包含该字段。

### POST /api/api-test/repos/{project_id}/sync

响应 `auto_cases` 追加：

```json
{"auto_cases": {"generated_definitions": 3, "generated_cases": 7, "truncated": false}}
```

## 鉴权

全部端点使用 `get_current_user` + `get_user_project_filter`；admin 全部，普通用户仅 project_ids。

## 审计

`api_cases.bulk_generate`：project_id、mode、cases_created、definitions_generated、trigger。
同步自动生成沿用 `api_change.auto_cases` 风格，新增 `api_cases.sync_auto_generate`。
