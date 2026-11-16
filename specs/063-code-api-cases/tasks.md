# 063 任务清单

## Phase 1 模型与迁移

- [x] T001 `CodeRepoBinding.auto_generate_cases` 列；`app/main.py` 幂等 DDL；`alembic/versions/063_code_api_cases.py`
- [x] T002 `app/db_models.py` 无需改动（模型已导出）；确认字段序列化

## Phase 2 服务

- [x] T003 新增 `app/services/api_code_cases.py`：`coverage_stats`、`bulk_generate_cases`
- [x] T004 支持 mode=missing/all、max_definitions、max_each、dry_run、engine=rules、truncated/error 汇总
- [x] T005 复用 `api_auto_cases._generate_drafts/_build_case`，补充 `auto_source`
- [x] T006 每日上限与请求级上限；`dry_run` 不写库

## Phase 3 路由与同步

- [x] T007 `GET /api/api-test/repos/{project_id}/case-coverage`
- [x] T008 `POST /api/api-test/repos/{project_id}/generate-cases`（403/404/400）
- [x] T009 binding 创建/更新/查询支持 `auto_generate_cases`
- [x] T010 `sync_binding` 成功后按开关自动生成（missing，max_definitions=5），统计写入 ApiSyncRecord.details
- [x] T011 审计 `api_cases.bulk_generate` / `api_cases.sync_auto_generate`

## Phase 4 前端

- [x] T012 RepoBindingPanel 显示覆盖率（总数/已覆盖/未覆盖/自动）
- [x] T013 「生成接口用例」Modal：模式、接口上限、每接口条数、dry-run、引擎
- [x] T014 绑定表单增加「同步后自动生成用例」开关
- [x] T015 tsc + build

## Phase 5 测试与验收

- [x] T016 `tests/unit/test_api_code_cases.py`：覆盖统计、missing 幂等、all 保留人工、dry-run、上限截断
- [x] T017 `tests/contract/test_api_code_cases_api.py`：200/403/404/422
- [x] T018 全量单测 + 核心契约
- [x] T019 真机：项目 47 绑定仓库同步 → 覆盖率 → 生成 → 用例可执行；开启自动开关后新增接口同步生成
- [x] T020 提交、合并 master、push local
