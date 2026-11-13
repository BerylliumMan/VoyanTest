# app/models/project.py
# 项目、环境、模块 ORM 模型
from sqlalchemy import Column, Integer, String, Text, Boolean, DateTime, ForeignKey, JSON, Float
from sqlalchemy.orm import relationship

from app.database import Base
from app.tz import now as tz_now


class Project(Base):
    __tablename__ = "projects"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, unique=True, nullable=False)
    description = Column(Text, nullable=True)
    base_url = Column(String, nullable=True)
    browser = Column(String, default="chromium")
    headless = Column(Boolean, default=True)
    # 040：项目级 AI 设置（{"api_ai_enabled": false}）；NULL=继承全局开关
    ai_settings = Column(JSON, nullable=True, default=None)
    # 057：项目级视觉差异阈值；NULL=使用全局 visual_diff_threshold
    visual_diff_threshold = Column(Float, nullable=True)
    # 059：项目级 API 并发上限；NULL=使用全局 project_api_concurrency
    max_concurrency = Column(Integer, nullable=True)
    # 062：项目级活跃批次上限；None=继承全局
    max_active_batches = Column(Integer, nullable=True)
    created_at = Column(DateTime(timezone=True), default=tz_now)

    test_cases = relationship("TestCase", backref="project", cascade="save-update, merge")
    environments = relationship("Environment", backref="project", cascade="all, delete-orphan")


class Environment(Base):
    __tablename__ = "environments"

    id = Column(Integer, primary_key=True, index=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    name = Column(String, nullable=False)
    base_url = Column(String, nullable=False)
    browser = Column(String, default="chromium")
    headless = Column(Boolean, default=True)
    is_default = Column(Boolean, default=False)
    # 预置 cookie 列表（执行前注入到浏览器上下文，避免重复登录）
    # 结构: [{"name": "session", "value": "xxx", "domain": "example.com", "path": "/"}]
    cookies = Column(JSON, default=list)
    # 接口测试变量与公共请求头（029）：[{"key","value","secret","enable"}]
    variables = Column(JSON, default=list)
    headers = Column(JSON, default=list)
    # 多域名服务表（031 US4）：{"auth": "http://a:8000", "gateway": "http://b:8080"}
    services = Column(JSON, default=dict)
    # 环境默认认证（033 US3）：auth 同构 JSON（无 inherit）；步骤/场景未显式配置时生效
    default_auth = Column(JSON, nullable=True)
    created_at = Column(DateTime(timezone=True), default=tz_now)


class Module(Base):
    __tablename__ = "modules"

    id = Column(Integer, primary_key=True, index=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    name = Column(String, nullable=False)
    description = Column(Text, nullable=True)
    parent_id = Column(Integer, ForeignKey("modules.id"), nullable=True, index=True)
    created_at = Column(DateTime(timezone=True), default=tz_now)

    test_cases = relationship("TestCase", backref="module", passive_deletes=True)
    children = relationship("Module", backref="parent", remote_side=[id])
