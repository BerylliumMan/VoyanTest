# 065 实现计划

## 结构

- `app/services/ui_impact.py`：变更文件 → 页面/用例匹配，`preview_impact`、`run_impact`。
- `app/routers/ui_page_router.py`：新增 `/ui-pages/impact/preview`、`/ui-pages/impact/run`。
- `app/services/api_code_cases.py`：`engine=llm` 接入 `enhance_cases_with_llm`，结果加 `engine/warnings`。
- `app/services/job_queue.py` + `app/services/queue_worker.py`：新增 `api_bulk_generate` kind；`app/routers/api_test/repos.py` 支持 `async`；新增 `GET /api/jobs/{id}`。
- `frontend/src/pages/ui_pages/index.tsx`：变更选跑 Modal；`frontend/src/pages/api_test/components/RepoBindingPanel.tsx`：引擎选择已在，补 async 选项与 job 轮询。

## 阶段

1. 065 分支/spec；LLM 引擎实现 + 单测。
2. 生成任务入队 + API + 测试。
3. 变更选跑服务/API/前端 + 测试。
4. 真机（demo 仓库变更选跑、LLM 失败回退、队列任务）。
5. 回归、镜像、合并、push local。

## 关键决策

- 变更匹配只认页面组件路径后缀，不做 import 图分析；共享文件由调用方显式列出受影响页面。
- 异步生成复用 `queued_jobs`，payload 存 project_id/参数，worker 内新建 session。
- LLM 追加草案后按 `max_each` 截断，优先保留 LLM 草案。
