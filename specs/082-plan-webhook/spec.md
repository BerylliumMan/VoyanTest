# Feature Specification: 计划 Webhook 通知

**Feature Branch**: `082-plan-webhook`
**Created**: 2026-12-09
**Status**: Draft

## 用户故事

### US1 项目级 Webhook 管理（P1）
测试负责人可为项目配置多个 Webhook，绑定到具体测试计划或整个项目，选择渠道（钉钉/企业微信/飞书/自定义），填写 URL、签名 secret、@手机号，启停与测试发送。

### US2 批次完成自动推送（P1）
批次结束（含环境重试/自愈后的最终状态）后，如果批次来自测试计划轮次，匹配项目/计划绑定的 Webhook 自动推送富文本：计划名、批次号、状态、通过/失败数、失败分类摘要、报告链接。推送失败只记录日志和 last_error，不影响批次与通知。

### US3 测试发送（P2）
保存前可「测试发送」，返回 HTTP 状态或错误信息，便于验证 URL/签名配置。

## 功能需求
- FR-001 订阅字段：project_id、plan_id(可空)、name、channel、url、secret、notify_on、at_mobiles、enabled。
- FR-002 CRUD：`/api/projects/{project_id}/webhooks`、`/api/webhooks/{id}`，项目权限校验。
- FR-003 批次完成时由 batch_finalize 调用 dispatch：按 project_id 与 plan_id 过滤；plan_id 为空=项目级全量。
- FR-004 渠道签名：钉钉 HMAC-SHA256(timestamp+"\n"+secret) 拼 `timestamp`+`sign`；飞书 timestamp+"\n"+secret；企业微信直接 JSON；自定义支持纯文本模板占位符。
- FR-005 消息内容含敏感信息脱敏（不输出 token/cookie）。
- FR-006 推送失败不影响主流程，记录 last_status/last_error/last_sent_at。

## 非目标
- 不做邮件/短信；不做失败重试队列与告警升级；不做外部回调鉴权（仅出站）。

## 验收
- SC-001 CRUD 与权限 403/404。
- SC-002 批次 799/825 完成后，绑定该计划的 webhook 收到一次请求（本地收包服务验证文本与签名）。
- SC-003 测试发送返回 200。
- SC-004 推送失败时批次仍正常 completed。
