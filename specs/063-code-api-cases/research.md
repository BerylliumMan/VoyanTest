# 063 研究记录

## R1 为什么不新建生成器

现有 `generate_cases_for_definition` 已被接口生成页与 047 使用，覆盖正向/缺必填/边界、鉴权登录关联、multipart 跳过。新增批量编排即可，避免两套生成逻辑漂移。

## R2 为什么以「无用例的接口」为主

047 只为变更命中且无用例的接口补一次。首次同步没有 diff，自然没有用例。以 definition 为粒度、用例存在性为条件，能同时服务首次同步与后续新增接口。

## R3 为什么不覆盖人工用例

自动生成质量低于人工用例；`mode=all` 也只处理带 `api_spec.meta.auto_generated` 的记录。人工用例永不被删除或覆盖。

## R4 限额策略

- 请求级：`max_definitions`（默认 20，1–200）、`max_each`（默认 3，1–10）。
- 全局每日：沿用 `api_auto_case_daily_limit`（默认 50），批量请求可临时提高但不超过硬上限 500。
- 同步自动生成：固定 `max_definitions=5`、`max_each=3`，避免同步被拖慢。

## R5 engine

MVP 只实现 `rules`；`llm` 参数保留，调用 `app/gen/api/llm_cases.py` 的入口若不可用则回退规则并记录 warning。避免本特性依赖 LLM 可用性。

## R6 同步联动位置

在 `sync_binding` 成功、`apply_extracted_apis` 之后执行；异常捕获后只记 warning，不影响同步状态。统计写入 `ApiSyncRecord.details`，不新增表。

## R7 覆盖率口径

- 接口总数：active `api_definitions`。
- 已覆盖：存在任意 active `test_cases(case_kind='api', api_definition_id=...)`。
- 自动生成：`api_spec.meta.auto_generated=true` 的用例所属接口数。
- 未覆盖：总数 - 已覆盖。

## R8 幂等

`mode=missing` 以「接口是否已有用例」为准；批量执行中新建用例后再次统计自然为已覆盖。`dry_run` 不写库。
