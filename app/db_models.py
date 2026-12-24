# app/db_models.py
#
# Re-export hub for SQLAlchemy ORM models.
#
# Models are physically defined under `app.models.*` (one domain per file).
# This module preserves the historical `from app.db_models import <Model>`
# surface so existing call sites (routers, crud, core, agent, alembic env)
# keep working unchanged.
#
# Adding a new model:
#   1. Define the SQLAlchemy class in the appropriate domain sub-module
#      under `app/models/` (each file imports `Base` from `app.database`).
#   2. Add a re-export line below.

# API testing (029): definitions / imports / datasets
from app.models.api_test import (  # noqa: F401
    ApiDataset, ApiDefinition, ApiImport, ApiMock, ApiRequestHistory, ApiScenario,
    ApiTestFile, ApiToken,
)

# Re-export the SQLAlchemy declarative Base so call sites that historically
# did `from app.db_models import Base` (alembic env, app.main) keep working.
from app.database import Base  # noqa: F401

# Auth / users / audit
from app.models.auth import (  # noqa: F401
    User, Session, AuditLog, ApiKey,
)

# Project / environment / module
from app.models.project import (  # noqa: F401
    Project, Environment, Module,
)

# Test cases and steps
from app.models.testcase import (  # noqa: F401
    TestCase, TestStep,
)

# Test suites (ordered case lists)
from app.models.suite import (  # noqa: F401
    TestSuite, TestSuiteCase,
)

# Run batch / runs / logs
from app.models.batch import (  # noqa: F401
    RunBatch, TestRun, RunLog,
)

# AI config
from app.models.config import AIConfig  # noqa: F401

# Prompt templates (versioned)
from app.models.prompt_template import PromptTemplate  # noqa: F401

# Distributed agent and agent log
from app.models.agent import (  # noqa: F401
    Agent, AgentLog,
)

# AI generation sessions, functional points, generated test cases,
# scheduled tasks and scheduled task runs
from app.models.gen import (  # noqa: F401
    GenSession, GenFunctionalPoint, GenTestCase,
    ScheduledTask, ScheduledTaskRun,
)

# CDP recording sessions
from app.models.recording import RecordingSession  # noqa: F401

# Notifications
from app.models.notification import Notification  # noqa: F401

# Agent definitions (server-side AI agents)
from app.models.agent import AgentDefinition  # noqa: F401

# Skills (configurable capability modules)
from app.models.skill import Skill  # noqa: F401

# Agent runs, messages, tool calls, snapshots
from app.models.agent_run import (  # noqa: F401
    AgentRun, AgentMessage, AgentToolCall, AgentRunSnapshot,
)

# 034 chat workbench: conversations / messages / case revisions
from app.models.chat import (  # noqa: F401
    ChatConversation, ChatMessage, CaseRevision,
)

# 040 API testing AI: analysis cache
from app.models.ai import ApiAiAnalysis  # noqa: F401

# 042 quality decisions: regression plans / flaky states / requirements
from app.models.quality import (  # noqa: F401
    QualityRegressionPlan, QualityFlakyState, QualityRequirement,
    QualityRequirementLink,
)

# 046 Java 接口自动提取与变更触发
from app.models.api_extract import (  # noqa: F401
    ApiChangeTrigger, ApiSyncRecord, CodeRepoBinding,
)
# 050 测试管理闭环
from app.models.test_plan import TestPlan, TestPlanItem  # noqa: F401
from app.models.test_cycle import TestCycle, TestCycleItem  # noqa: F401
from app.models.comment import Comment  # noqa: F401
from app.models.case_review import CaseReview  # noqa: F401
from app.models.visual import VisualBaseline
from .models.infra import BatchControl, QueuedJob, WorkerHeartbeat

# 064 前端代码生成 UI 用例
from app.models.ui_page import (  # noqa: F401
    FrontendRepoBinding, UiGenerationSession, UiPage, UiPageCaseLink,
)

# 068 影响域 / GitLab 集成
from app.models.impact import GitLabIntegration, ImpactArea  # noqa: F401
from app.models.data_pool import TestDataItem, TestDataPool  # noqa: E402,F401
from app.models.virtual_service import VirtualService  # noqa: E402,F401

from app.models.storage_state import StorageState  # noqa: E402,F401  075
from app.models.element import UiElement  # noqa: F401

from app.models.webhook import WebhookSubscription  # noqa: E402,F401

from app.models.agent_harness import (  # noqa: E402,F401  092/097
    AgentArtifact,
    AgentApproval,
    AgentEvent,
    HarnessChange,
    HarnessInsight,
    HarnessKnowledge,
    HarnessMessage,
    HarnessTeam,
    HarnessTeamEvent,
    HarnessTeamTask,
    AgentProfile,
    AgentSession,
)
