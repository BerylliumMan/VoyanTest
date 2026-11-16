# 063 实施计划

## 技术上下文

- 现有链路：`app/routers/api_test/repos.py`（绑定/同步）、`app/services/api_sync.py`（拉取+提取+合并 `api_definitions`）、`app/gen/api/generator.py::generate_cases_for_definition`（规则生成）、`app/services/api_auto_cases.py`（047 变更补用例）。
- 生成器输入：definition dict（id/name/method/path/request_schema/response_schema）+ options（normal/missing_required/boundary/max_cases_per_operation/skip_multipart）+ 可选 auth_definition。
- 用例落库：`TestCase` + `api_spec` JSON；编号走 `get_next_project_case_number`。
- 前端：`frontend/src/pages/api_test/components/RepoBindingPanel.tsx`。
- 迁移：启动幂等 DDL + `alembic/versions/063_code_api_cases.py`。

## 结构

```text
app/services/api_code_cases.py        # 覆盖率统计 + 批量生成编排
app/routers/api_test/repos.py         # 新增覆盖率/批量生成端点 + binding 字段
app/gen/api/generator.py              # 复用小改（如需 engine 参数）
app/services/api_sync.py              # 同步后可选自动生成
app/models/api_extract.py             # auto_generate_cases 列
frontend/src/pages/api_test/components/RepoBindingPanel.tsx
tests/unit/test_api_code_cases.py
tests/contract/test_api_code_cases_api.py
```

## 核心函数

```python
async def coverage_stats(db, project_id) -> dict
async def bulk_generate_cases(
    db, *, project_id, mode="missing", max_definitions=20, max_each=3,
    dry_run=False, engine="rules", trigger="manual", now=None,
) -> dict
```

规则：

- `mode=missing`：只选 active 且没有任何 api 用例的 definition。
- `mode=all`：只重建 `api_spec.meta.auto_generated` 的用例；人工用例跳过。
- 已设置 `auto_case_generated_at` 的 definition 在 `missing` 模式跳过；`all` 模式允许重新生成但先删除旧自动用例或跳过已覆盖（MVP 选择跳过，避免误删）。
- `dry_run` 只返回将生成的接口数与预估条数。

## 阶段

1. 模型/迁移：绑定加 `auto_generate_cases`。
2. 服务：覆盖率 + 批量生成 + 限额。
3. 路由：`GET /repos/{project_id}/case-coverage`、`POST /repos/{project_id}/generate-cases`；binding 创建/更新接受开关。
4. 同步联动：`sync_binding` 成功且开关开启 → 调批量生成（missing，小限额），统计写入 `ApiSyncRecord.details["auto_cases"]`。
5. 前端：覆盖率卡片、生成按钮/弹窗、开关。
6. 测试与真机：单测/契约；用项目 47 的绑定仓库或本地构造 definitions 验证。

## 风险

- 每日上限（默认 50）会截断大批量：批量接口使用独立请求级上限，但仍受 `api_auto_case_daily_limit` 保护；返回 `truncated`。
- 规则生成对复杂 schema 覆盖有限：保留 engine=llm 扩展点。
- 自动生成用例质量：默认不进回归计划，需人工确认后加入。
