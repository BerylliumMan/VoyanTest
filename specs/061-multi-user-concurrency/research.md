# Research

## R1 为什么按 (project, user) 而不是 project
UI 浏览器有 cookie/登录态/当前页，天然属于一次用户执行；同项目不同用户共享会串页面。按 owner 分池后，锁也按 owner，天然并行。

## R2 兼容
`owner_id` 默认 0，内部调用/浏览器管理页不传时维持旧行为；报告字段不变。

## R3 录制隔离
每用户一个 `PlaywrightMCPManager(shared_cdp=True)`，后台任务常驻；`_recording_managers[user_id]`。停止录制只解绑会话，浏览器保留复用；shutdown 统一关闭。

## R4 生成归属
`AnalysisSession.user_id` 在上传时写入；所有按 session_id 的路由先校验。DB `GenSession.user_id` 已存在，回退查询加过滤。

## R5 并发上限
上传时统计该用户在 `_sessions` 中 status in pending/analyzing 的数量；全局同理。超限 429，避免 N 个用户同时打满模型。

## R6 同用户串行
BrowserPool 的 `(project, user)` 锁覆盖整批 UI；API 批次继续 `nullcontext`。
