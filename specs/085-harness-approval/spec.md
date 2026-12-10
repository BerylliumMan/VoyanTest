# 085 Harness 批处理审批

## 目标
Harness 执行遇到高风险/人工确认步骤时暂停，等待审批后继续或拒绝；审批过程写入 trace/checkpoint。

## 用户故事
- US1：步骤标记 `structured_step.requires_approval=true` 或动作命中配置的高风险清单时，执行到该步前进入 `WAITING_APPROVAL`，不产生副作用。
- US2：admin/运行创建者可查询待审批列表，批准后继续执行，拒绝后运行 `STOPPED` 且该步 `SKIPPED`。
- US3：审批超时（默认 600s）自动拒绝并记录原因；所有审批动作写 trace。

## 功能需求
- FR-001 config：`harness_approval_enabled=False`、`harness_approval_timeout_s=600`、`harness_approval_actions="upload,delete,submit"`。
- FR-002 `core/harness/approval.py`：内存审批注册表 + asyncio.Event；`wait_for_decision`、`decide`、`pending_requests`、`get_request`。
- FR-003 Runner 执行前检查审批；暂停时保存 checkpoint、trace `approval_required`。
- FR-004 REST：GET `/api/harness/approvals`、GET `/api/harness/runs/{id}/approval`、POST `/api/harness/runs/{id}/approve`。
- FR-005 审批权限：admin 或运行创建者；重复审批 409。
- FR-006 拒绝→运行 STOPPED，error「审批被拒绝」；超时同拒绝且原因为「审批超时」。
- FR-007 默认关闭，不影响现有 OTA/harness 行为。

## 非目标
跨进程审批（batch worker 与 API 不在同进程时不支持，v1 仅 API 内 harness run）；审批通知渠道。
