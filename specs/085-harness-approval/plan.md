# 085 Plan
- core/harness/approval.py：ApprovalRequest + registry + wait/decide/pending。
- core/harness/graph.py：HarnessNode 增加 requires_approval，compile_case_steps 读取 structured_step.requires_approval。
- core/harness/runner.py：执行前审批门；暂停/恢复状态、trace。
- app/config.py：三个配置项。
- app/routers/harness_router.py：三个接口 + payload 带 approval 信息。
- 测试：tests/unit/test_harness_approval.py、tests/contract/test_harness_approval_api.py。
- 文档：docs/harness.md 增加 084/085 章节。
