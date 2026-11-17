# Tasks

## US2 LLM
- [x] T001 `api_code_cases` 实现 engine=llm（规则 + LLM 追加、截断、warnings）
- [x] T002 单测：LLM 成功追加、失败回退、dry_run 不调用
- [x] T003 契约：engine=llm 返回 warnings/engine

## US3 队列
- [x] T004 `job_queue`/`queue_worker` 增加 `api_bulk_generate`
- [x] T005 generate-cases 支持 async + GET /api/jobs/{id}
- [x] T006 单测/契约：入队、消费、权限

## US1 变更选跑
- [x] T007 `app/services/ui_impact.py` 匹配页面/用例
- [x] T008 预览/执行 API + 准入 + 后台执行
- [x] T009 单测/契约
- [x] T010 前端「变更选跑」Modal

## 收尾
- [x] T011 真机：demo 变更文件选跑、LLM 回退、队列任务
- [x] T012 全量回归、镜像、合并、push local
