# 064 实施计划

## 技术上下文

- 后端：FastAPI + SQLAlchemy async + PostgreSQL；SQLite 单测。
- 前端：React + Arco。
- 复用：`core.git_sync` 克隆/更新、`app.gen.page_inventory._collect_rows`、`app.gen.feature_extractor.generate_test_cases_for_fps`、`app.gen.adapter.import_test_cases`。
- 新增解析器：纯 Python 静态扫描，不引入 Node 运行时依赖；解析失败给出 warnings，可手工补路由。

## 结构

```text
core/ui_scan/
  __init__.py
  route_scanner.py          # React/Vue 路由扫描
app/models/ui_page.py       # FrontendRepoBinding / UiPage / UiPageCaseLink / UiGenerationSession
app/services/ui_sync.py     # 克隆/扫描/upsert 页面
app/services/ui_capture.py  # 多页登录采集
app/services/ui_case_gen.py # 按页面生成 + 校验 + 预览/导入
app/routers/ui_page_router.py
tests/unit/test_route_scanner.py
tests/unit/test_ui_case_gen.py
tests/contract/test_ui_pages_api.py
frontend/src/pages/ui_pages/index.tsx
```

## 阶段

1. 模型/迁移：4 张表、幂等 DDL、alembic 064。
2. 路由扫描：React/Vue 解析、单元测试。
3. 前端仓库绑定与同步：克隆、扫描、upsert、API。
4. 多页采集：登录一次、逐页控件/标题/截图、API。
5. 生成：页面→FunctionalPoint、真值入 prompt、校验器、预览 session、导入。
6. 前端页面：绑定/扫描/页面表/采集/生成预览/导入。
7. 真机：示例 React + Vue 仓库各至少 3 页；生成并执行 1 条。
8. 回归、镜像、合并、推送。

## 关键决策

- 独立 `frontend_repo_bindings`，不修改 063 的后端绑定唯一约束。
- 生成走现有 LLM 管线，页面清单作为 grounding；校验器是最后防线。
- 生成预览落库，避免重复生成；导入复用 063 的 adapter。
- 采集顺序执行，控制资源；不并行打开多页。
- 截图存 `data/ui_pages/{project_id}/page_{id}.png`，DB 存相对路径。
