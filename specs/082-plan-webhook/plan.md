# Implementation Plan: 计划 Webhook 通知

## 技术上下文
- 后端：FastAPI + SQLAlchemy async；新表 `webhook_subscriptions`；httpx 出站；幂等 DDL + Alembic 082。
- 触发点：`app/services/batch_finalize.finalize_batch` 在通知之后调用 `dispatch_batch_webhooks`。
- 计划解析：batch.source=="test_cycle" → TestCycle.plan_id；parent_batch_id 链向上解析；无计划时按项目级。
- 前端：`/webhooks` 页面（项目级过滤，CRUD + 测试发送），挂在「系统」分组。

## 结构
- `app/models/webhook.py`：WebhookSubscription
- `app/services/webhooks.py`：sign/dingtalk/wecom/feishu/custom、build_message、send_one、dispatch_batch_webhooks
- `app/routers/webhook_router.py`
- `alembic/versions/082_plan_webhooks.py`
- `frontend/src/pages/webhooks/index.tsx`、routes/locale/layout

## 阶段
1. 模型/路由/服务/DDL/迁移
2. batch_finalize 接入 + 幂等/失败隔离
3. 单测 + 契约 + 前端 + 构建
4. 真机收包验证 + 镜像 + 提交合并 push
