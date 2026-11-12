# Tasks: P0 可靠性

- [x] T001 调研 MCP/manager/启动恢复/CI 现状
- [x] T002 实现 `_resolve_cdp_ws`（/json/list、/json/new 回退）
- [x] T003 `_attach_cdp` manager 分支支持 cdp_url
- [x] T004 `_pick_active_manager` 确保 shared_cdp
- [x] T005 单测：CDP 页面选择/新建回退/manager 分支
- [x] T006 新增 `app/services/recovery.py::recover_interrupted_runs`
- [x] T007 启动序列接入恢复（app/main.py）
- [x] T008 单测：批次/运行收敛、幂等、轮次回填
- [x] T009 CI 增加 contract 步骤
- [x] T010 真机录制 start→events→stop
- [x] T011 真机重启恢复验证
- [x] T012 全量单测+契约回归
- [x] T013 构建 voyantest:056 并替换容器
- [x] T014 提交/合并 master/push local
