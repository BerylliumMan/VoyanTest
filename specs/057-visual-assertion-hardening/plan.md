# Implementation Plan: 057

## 技术上下文
- 后端：FastAPI + SQLAlchemy async + Pillow；现有 `app/services/visual_regression.py`、`app/routers/visual_router.py`。
- 前端：React + Arco；报告页 `frontend/src/pages/reports/index.tsx`，路由 `frontend/src/routes.ts`。
- 迁移：`app/main.py` 幂等 ALTER（057 仅 projects 一列）。
- 测试：`tests/unit/test_visual_regression.py`、`tests/contract/test_visual_api.py`、新增断言测试。

## 结构
- `app/services/visual_regression.py`：compare_images 返回 diff Image；maybe_compare_run 保存 diff png；resolve_threshold(db, project_id)。
- `app/routers/visual_router.py`：diff 图、基线列表/删除、项目阈值。
- `app/models/project.py`：visual_diff_threshold。
- `app/routers/recordings/__init__.py`：断言事件补 selector/target_name。
- `core/cdp_events_to_steps.py`：assert_visible 保留 selector。
- `core/step_intent.py` / `core/mcp_args.py`：assert_visible 不降级，映射 browser_evaluate。
- `frontend/src/pages/visual/index.tsx`：基线管理；routes/locale。
- 前端 reports：diff 图链接 + 阈值展示。

## 阶段
1. 数据/服务：阈值列、diff 图生成与保存。
2. 接口：diff 图、基线列表/删除、阈值 PUT。
3. 断言：录制捕获、转换、执行映射。
4. 前端：基线页、报告 diff、断言 selector 提示。
5. 测试/真机/镜像/提交。
