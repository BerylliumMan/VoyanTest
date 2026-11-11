# Tasks: 并行执行与自动分片

**Branch**: `051-parallel-execution`
**Spec**: specs/051-parallel-execution/spec.md

## Phase 1 - 调研与基础（T001-T005）

- [x] T001 写 spec/plan/research/data-model/contracts/quickstart
- [x] T002 确认 `run_api_case_server` 的 session/commit 边界与并发安全性
- [x] T003 抽出单条 API 用例执行 helper（不改行为）
- [x] T004 `app/config.py` 新增 `batch_api_concurrency`（默认 4，1–32）
- [x] T005 `app/models/batch.py` 加字段；`app/main.py` 幂等 DDL

## Phase 2 - API 并发与锁解耦（T006-T012）

- [x] T006 新增 `core/runner/_parallel.py`：信号量调度器（保序结果）
- [x] T007 `_orchestrator.py` all-API 批次跳过项目锁
- [x] T008 API 用例每例独立 `AsyncSessionLocal`，并发执行
- [x] T009 停止/暂停/取消语义在并发模式生效
- [x] T010 `BatchRunRequest.concurrency` 透传 + 1–32 校验
- [x] T011 批次写 `parallelism`；run 写 `worker_label=server:<slot>`
- [x] T012 单测：并发上限、保序、失败隔离、停止、锁跳过

## Phase 3 - 多客户端分片（T013-T018）

- [x] T013 分片计划：按在线客户端切分 case_ids
- [x] T014 `batch-run` 支持 `shard_agents/shard_count/agent_names`
- [x] T015 分片派发与聚合；掉线标记分片 failed
- [x] T016 停止时取消所有分片
- [x] T017 契约测试：分片参数/错误码/报告字段
- [x] T018 真机验证：2 客户端各跑一半

## Phase 4 - UI worker 池（T019-T023，默认关闭）

- [ ] T019 `BrowserPool` key 改为 `(project_id, slot)`
- [x] T020 `ui_workers` 配置与 slot 队列调度
- [x] T021 worker_label=server:<slot>；默认 1 零差异
- [x] T022 单测：worker 并行、默认串行
- [x] T023 文档标注登录态/资源约束

## Phase 5 - 回归与发布（T024-T030）

- [x] T024 报告接口/前端展示 parallelism 与分片
- [ ] T025 全量单测 + 契约回归
- [x] T026 真机：API 并发耗时对比
- [x] T027 真机：API/UI 互不阻塞
- [ ] T028 镜像 voyantest:051 + 容器健康
- [ ] T029 提交并推送 051 分支
- [ ] T030 合并 master、部署验证
