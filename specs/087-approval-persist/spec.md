# 087 Harness 审批跨进程持久化

## 背景
085 的审批注册表在 API 进程内存，worker 批次触发的审批 API 不可见，也无法重启恢复。

## 需求
- FR-001 审批单落盘到共享目录 `HARNESS_APPROVAL_DIR`（默认 `data/harness/approvals/{run_id}.json`）。
- FR-002 审批单包含 run_id/node_id/order/action/description/status/created_at/decided_at/decided_by/comment/case_id/case_name/project_id。
- FR-003 runner 等待时每 0.5s 轮询文件；API 批准/拒绝写文件；同进程等待者即时唤醒；超时按拒绝。
- FR-004 审批列表/详情/审批接口从文件读取，不再依赖 API 进程内运行注册表。
- FR-005 兼容旧行为：同进程 approvals 仍即时生效；无状态 run 的审批按项目权限校验。
- FR-006 决策后清理审批文件，避免残留。

## 验收
- worker 批次触发审批 → API UI/接口可见并批准 → worker 继续执行、批次通过。
- 单测覆盖外部进程直接改文件导致 runner 继续。
- 全量单测通过，镜像部署健康。
