# 094 Research — 重构评估与热点拆分

完整评估见 `docs/重构评估与P0方案.md`，要点：

- 体量：437 py / 10.9 万行；161 前端文件 / 3.7 万行；89 路由文件；72 服务；34 模型；352 测试文件；89 spec。
- 重复来源：
  - `ensure_project_access` 定义 19 处（test_plan、quality/common、chat/conversations、visual_router、agent_harness、api_test×13）；`get_user_project_filter` 被 95 文件引用、149 处调用。
  - `create_run_batch` 28 处；`notify_batch_completed/finalize_batch` 20+ 处；审计已发现漏 finalize / 暂停失效 / 异常未收敛。
  - `_orchestrator.py` 35 处执行分支；`agent_bridge.py` 56 方法 / 3580 行。
- 决策：
  - **不重写**：测试网、边角规则、交付节奏与客户端兼容。
  - **先统一入口**：批次生命周期与权限校验（收益最高、改动机械）；再拆热点（main.py DDL 先做）；旧 Harness 标弃用（P1 删除）。
  - `ensure_project_access(user, None)` 默认 403；聊天/旧 Harness 用 optional 显式放行（保持原行为）。
  - finalize 幂等：DB 条件 UPDATE `finalized_at` 抢占；异常回滚标记，保留重试。
  - wrapper 保留原 `user_id`；不改变通知正文与通知接收人。
- 被否决方案：
  - 重写成新服务/新执行内核：风险高、冻结期不允许。
  - 仅加文档不动代码：审计暴露的漏收尾/重复权限仍会复发。
  - `run_batch_test_cases` 内部自动 finalize：会与调用方 user_id 冲突且覆盖不全（分片/agent_bridge）。
