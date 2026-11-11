# Spec: 失败自愈闭环

**Feature**: 052-failure-self-heal | **Status**: Draft | **Depends**: 047/048/049/051

## 用户故事

- **US1（P1）定位器失效自动修复**：定位失败且该步骤存有学习定位器时，平台自动清理过期定位器并重跑一次，让执行器重新学习；不重复失败。
- **US2（P1）修复建议**：报告详情可查看失败原因、可自动修复性与建议动作（重跑、重学定位、修断言、查环境/鉴权）。
- **US3（P2）受控重试**：自愈重试只针对 locator 失败、最多 1 轮、幂等、总量上限，不产生链式重试。
- **US4（P2）结果可见**：批次报告展示自愈清理数量与重试批次链接。

## 功能需求

- FR-001 仅对 `failure_kind='locator'` 的失败尝试自愈。
- FR-002 从失败 run 的报告步骤中定位失败步骤，匹配 `test_steps.learned_locator` / `healed_selector` 非空的步骤并清空。
- FR-003 清理数量 >0 时创建自愈重试批次（`parent_batch_id` + `auto_retry=true`），仅含对应用例，最多 `self_heal_max_cases`（默认 20）。
- FR-004 自愈批次不再触发自愈（`parent_batch_id` 非空即停止），保证最多一轮。
- FR-005 批次 `failure_summary.self_heal` 写入 `{locators_cleared, retry_batch_id, candidates}`。
- FR-006 `GET /api/reports/runs/{id}/self-heal` 返回 `failure_kind/can_auto_heal/cleared_steps/suggestions/actions`。
- FR-007 `POST /api/reports/runs/{id}/self-heal` 手动执行同一逻辑；无可自愈项返回 409；无权限 404。
- FR-008 断言/鉴权/环境/脚本失败不自动修改任何用例数据，只给建议。
- FR-009 自愈失败不阻断批次收尾与通知（异常仅告警）。
- FR-010 开关 `SELF_HEAL_ENABLED`（默认 true）可关闭自动自愈。

## 成功标准

- SC-001 带过期 learned_locator 的定位失败用例，自愈后重跑批次中该步骤重新学习并成功（真机）。
- SC-002 清理与重试最多一次，批次数不增长超过 1。
- SC-003 analyze 接口对五类失败均返回非空建议且 `can_auto_heal` 判定准确。
- SC-004 现有 049 环境重试与通知行为不变。

## 非目标

- 不自动修改断言期望值；不自动改脚本源码；不做视觉修复。
