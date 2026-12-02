# 073 Plan
## 后端
- 新增 `app/routers/search_router.py`（prefix `/api/search`），5 组查询，复用 `get_user_project_filter`；`app/main.py` 注册。
## 前端
- `frontend/src/components/GlobalSearch/index.tsx`：模态+防抖+分组+跳转，事件 `open-global-search`。
- `frontend/src/layout.tsx` 挂载；`frontend/src/components/NavBar/index.tsx` 增加搜索按钮。
- `frontend/src/pages/dashboard/index.tsx`：role + metrics，admin 系统运行卡片。
- `frontend/src/utils/savedViews.ts` + `frontend/src/pages/plans/index.tsx`：保存/恢复筛选视图。
## 测试
- 后端接口 smoke（登录后 GET /api/search）。
- 前端 tsc/build + Playwright 真机。
