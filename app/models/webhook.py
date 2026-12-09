# app/models/webhook.py
# 082 计划 Webhook 通知：项目级/计划级出站订阅
from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
)

from app.database import Base
from app.tz import now as tz_now


class WebhookSubscription(Base):
    """Webhook 订阅：绑定项目或具体测试计划。"""

    __tablename__ = "webhook_subscriptions"

    id = Column(Integer, primary_key=True, index=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    # 为空表示项目级全量；绑定计划时仅该计划的轮次批次会推送
    plan_id = Column(Integer, ForeignKey("test_plans.id", ondelete="SET NULL"), nullable=True, index=True)
    name = Column(String(200), nullable=False)
    # dingtalk / wecom / feishu / custom
    channel = Column(String(16), nullable=False, default="custom")
    url = Column(Text, nullable=False)
    secret = Column(String(200), nullable=True)
    # 预留事件过滤，v1 仅 batch_finished
    notify_on = Column(JSON, nullable=True)
    at_mobiles = Column(JSON, nullable=True)
    enabled = Column(Boolean, nullable=False, default=True)
    last_status = Column(String(32), nullable=True)
    last_error = Column(Text, nullable=True)
    last_sent_at = Column(DateTime(timezone=True), nullable=True)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime(timezone=True), default=tz_now, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=tz_now, onupdate=tz_now, nullable=False)


__all__ = ["WebhookSubscription"]
