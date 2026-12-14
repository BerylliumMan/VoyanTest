# app/models/__init__.py
#
# Public surface of the app.models package.
#
# This package hosts two families of classes that share the same name
# (e.g. `Agent` exists as both a Pydantic schema and a SQLAlchemy ORM):
#
#   * Pydantic request/response schemas -> accessible as `app.models.Agent`
#     (preserves the historical `from app import models` contract used by
#     routers, see app/routers/agent_router.py and scheduler_router.py).
#
#   * SQLAlchemy ORM models -> split into domain sub-modules so that
#     `app.db_models` can stay a thin re-export hub while every model
#     class is still registered with `Base.metadata` the moment
#     `app.models` is imported (important for alembic autogenerate).
#
# Import the sub-modules here for their side effect: each one defines
# SQLAlchemy declarative classes that register themselves with Base.

# --- Pydantic schemas (re-exported for backwards compat) ---
from .schemas import (  # noqa: F401
    # auth
    LoginRequest, LoginResponse, ChangePasswordRequest,
    UserCreate, UserUpdate, UserResponse, ResetPasswordRequest,
    # project / environment / module
    ProjectBase, ProjectCreate, ProjectUpdate, Project,
    EnvironmentBase, EnvironmentCreate, EnvironmentUpdate, Environment,
    ModuleBase, ModuleCreate, ModuleUpdate, Module,
    # testcase
    TestCaseBase, TestCaseCreate, TestCaseUpdate, TestCaseDatasetUpdate, TestCase, TestCasePage,
    TestStepBase, TestStepCreate, TestStepCreatePayload, TestStepUpdate, TestStep,
    # batch
    RunBatchCreate, RunBatch, RunBatchUpdate, TestRun,
    # suite
    TestSuiteCreate, TestSuiteUpdate, TestSuite, TestSuiteCaseItem, SuiteRunRequest,
    # schedule
    ScheduleBase, ScheduleCreate, ScheduleUpdate, Schedule,
    # agent
    AgentCreate, AgentUpdate, Agent, AgentLog, AgentLogPage,
    # audit
    AuditLogResponse, AuditLogPage,
)

# --- SQLAlchemy ORM sub-modules (imported for side effects: register on Base.metadata) ---
from . import auth  # noqa: F401
from . import project  # noqa: F401
from . import testcase  # noqa: F401
from . import suite  # noqa: F401
from . import batch  # noqa: F401
from . import config  # noqa: F401
from . import agent  # noqa: F401
from . import gen  # noqa: F401
from . import notification  # noqa: F401
from . import quality  # noqa: F401
from . import test_plan  # noqa: F401
from . import test_cycle  # noqa: F401
from . import comment  # noqa: F401
from . import case_review  # noqa: F401
from . import visual
from . import infra

# 064 前端代码生成 UI 用例
from . import ui_page  # noqa: F401

# 068 影响域 / GitLab 集成
from . import impact  # noqa: F401
from . import data_pool
from . import virtual_service

from . import storage_state  # noqa: E402,F401  075
from . import element

from . import webhook  # noqa: E402,F401

from . import agent_harness  # noqa: E402,F401  092
