# 087 Plan
- `core/harness/approval.py` 改为文件存储 + 本地内存镜像：`_write/_read/approval_dir`，request 轮询，decide 写文件并唤醒。
- `core/harness/runner.py::_wait_approval` 传入 case_id/case_name/project_id。
- `app/routers/harness_router.py`：列表直接用审批单的项目字段；详情/审批在无本地 run state 时按项目权限放行。
- `core/runner/_orchestrator.py`：把真实 case_name/project_id 传给 RunContext。
- 测试：单测外部决定、契约 API；真机 worker 批次审批。
- 无数据库迁移，无前端改动。
