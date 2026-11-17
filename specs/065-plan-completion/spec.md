# 065 计划收口：变更选跑、LLM 批量生成、生成任务入队

## 背景

064 的 Phase 4 预留为「git diff → 受影响页面 → 只跑关联用例」；063 的 `engine=llm` 当前回退规则；062 的任务队列只接批次，生成类任务仍进程内。本 spec 收口这三项已立项遗留，不扩展未立项的平台化功能。

## 用户故事

### US1 变更文件选跑 UI 用例（P0）

作为测试人员，我提交一批变更文件路径，系统匹配到对应 UI 页面及关联用例，预览后一键建批执行，避免全量回归。

验收：
- 匹配规则：页面 `component_path`（如 `./pages/Users`）与变更文件（如 `src/pages/Users.tsx`、`pages/Users.vue`）按去扩展名后的路径后缀匹配。
- 未命中任何页面的文件放入 `unmatched`；命中页面的用例来自 `ui_page_case_links`。
- 预览接口只读；执行接口创建 `source="ui_impact"` 批次并后台执行，遵守准入。
- 前端页面提供「变更选跑」入口：粘贴文件列表 → 预览页面/用例 → 执行 → 跳报告。

### US2 LLM 批量生成接口用例（P0）

作为测试人员，我在批量生成时选择 `engine=llm`，规则草案之上追加 LLM 边界/异常用例，硬规则不通过即丢弃。

验收：
- 每个接口先走规则生成，再调用 `enhance_cases_with_llm`；通过的草案追加，总数不超过 `max_each`。
- LLM 未配置/超时/输出非法时回退规则草案，结果 warnings 说明原因，不返回 500。
- `dry_run` 不调用 LLM，仅估算规则条数并提示。
- 返回增加 `engine`/`warnings` 字段。

### US3 生成任务入队（P1）

作为平台，批量生成接口用例可入 PostgreSQL 队列，由任意 executor 消费；提交方拿到 job id 轮询结果。

验收：
- `POST /api/api-test/repos/{project_id}/generate-cases` 支持 `async=true`，入队 `api_bulk_generate` 并返回 `{job_id,status:"queued"}`。
- queue worker 执行后写 job result（统计 JSON）与 status；失败可重试。
- `GET /api/jobs/{job_id}` 返回 status/result/error；仅创建者或 admin 可查。
- 队列关闭时 `async=true` 返回 400，引导同步调用。

## 非目标

- 不做 GitLab/Jenkins webhook 对接，变更文件由调用方传入。
- 不做动态路由参数推导、Next/Nuxt、storage_state。
- 不做生成任务的实时进度推送。
- 不做节点标签调度。

## 成功指标

- 变更文件到页面匹配准确率（示例仓库）100%，未关联页面的文件不误跑。
- LLM 批量生成失败时 0 个 500，规则用例仍可落库。
- 队列重启后任务不丢（job 仍在 queued/running，租约后可重试）。
