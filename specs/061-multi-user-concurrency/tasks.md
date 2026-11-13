# Tasks

- [ ] T001 BrowserPool 键改 (project_id, owner_id)，兼容默认 0
- [ ] T002 run_test_case/run_batch_test_cases 增加 owner_id 并用于锁/manager
- [ ] T003 执行路由传入 user.id（batch/single/module/client）
- [ ] T004 录制按用户 manager 字典 + 后台任务
- [ ] T005 录制全局并发上限与 shutdown 清理
- [ ] T006 AnalysisSession 加 user_id/project_id 并在 upload 写入
- [ ] T007 gen status/preview/import/cancel 归属校验
- [ ] T008 生成每用户/全局并发上限 429
- [ ] T009 DB 回退查询按 user 过滤
- [ ] T010 单测：BrowserPool 隔离、录制选择、gen 归属/上限
- [ ] T011 契约：跨用户 gen 404、429
- [ ] T012 真机：双用户录制隔离
- [ ] T013 真机：同项目双用户 UI 并发、同用户串行
- [ ] T014 全量回归、镜像、合并 master、push local
