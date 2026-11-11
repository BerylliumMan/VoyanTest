# Quickstart: 验证失败自愈

1. 准备用例：步骤含 `learned_locator`，页面元素被改名导致定位失败。
2. 跑批次，确认 `failure_kind=locator`。
3. 查看报告：`GET /api/reports/runs/{id}/self-heal` → `can_auto_heal=true`。
4. 批次收尾应自动生成重跑批次；`failure_summary.self_heal.locators_cleared >= 1`。
5. 重跑批次成功后，原步骤 `learned_locator` 被重新学习；不再产生第三批。
6. 关闭 `SELF_HEAL_ENABLED=false` 重启，验证不再自动重跑。
