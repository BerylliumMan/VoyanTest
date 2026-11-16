# 064 Tasks

## Phase 1 模型与扫描

- [x] T001 新增 `app/models/ui_page.py`（FrontendRepoBinding/UiPage/UiPageCaseLink/UiGenerationSession）
- [x] T002 注册模型到 `app/models/__init__.py`、`app/db_models.py`
- [x] T003 建表/索引由启动 create_all 与 alembic 064 覆盖
- [x] T004 `alembic/versions/064_ui_from_frontend.py`
- [x] T005 `core/ui_scan/route_scanner.py`：React JSX/对象路由
- [x] T006 扫描器支持 Vue routes 数组
- [x] T007 `tests/unit/test_route_scanner.py`

## Phase 2 前端仓库同步

- [x] T008 `app/services/ui_sync.py`：克隆/更新、认证、扫描、upsert/offline
- [x] T009 `app/routers/ui_page_router.py` 绑定 CRUD/测试/同步
- [x] T010 权限与审计
- [x] T011 `tests/contract/test_ui_pages_api.py` 绑定/扫描

## Phase 3 多页采集

- [x] T012 复用 `page_inventory` 的 cookies/控件采集 helper
- [x] T013 `app/services/ui_capture.py` 多页顺序采集/截图/超时
- [x] T014 采集 API
- [x] T015 单测（fake playwright 或 monkeypatch）

## Phase 4 生成/校验/导入

- [x] T016 `app/services/ui_case_gen.py` 页面→FunctionalPoint→LLM
- [x] T017 `validate_ui_cases` 真值校验
- [x] T018 预览 session 落库
- [x] T019 导入 adapter + `ui_page_case_links`
- [x] T020 生成/导入/覆盖率 API
- [x] T021 `tests/unit/test_ui_case_gen.py`（校验器）

## Phase 5 前端

- [x] T022 `frontend/src/pages/ui_pages/index.tsx` 绑定/扫描/页面表/采集
- [x] T023 生成预览 Modal 与导入
- [x] T024 routes/locale/layout 入口
- [x] T025 tsc + build

## Phase 6 验收

- [x] T026 示例 React 仓库扫描/采集/生成/执行
- [x] T027 示例 Vue 仓库扫描
- [x] T028 全量单测/核心契约/镜像/合并/push local
