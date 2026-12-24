"""Contract tests conftest — async DB engine + sync TestClient.

Contract tests use BackgroundTasks that run in a thread pool. The global
conftest uses :memory: + StaticPool, which cannot handle concurrent
connections from background threads (StaticPool has only one connection).
This conftest replaces the engine with a file-based SQLite (async via
``aiosqlite``) that supports multiple concurrent connections from threads.

The file (test_contract.db) is created in the project root and cleaned
up after the session.
"""
import os
import pytest
import pytest_asyncio
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool
from fastapi.testclient import TestClient

CONTRACT_DB = os.environ.get("CONTRACT_DB", "test_contract.db")
TEST_DATABASE_URL = f"sqlite+aiosqlite:///{CONTRACT_DB}"

os.environ["DATABASE_URL"] = TEST_DATABASE_URL
# 安全修复后默认管理员密码不再硬编码；合同测试固定使用测试密码，避免随机密码导致登录 401
os.environ.setdefault("DEFAULT_ADMIN_PASSWORD", "Admin@2024")

from app.database import Base, get_async_db, AsyncSessionLocal as OrigAsyncSessionLocal
from app.main import app
from app import db_models
from app.auth import hash_password


@pytest.fixture(scope="session")
def event_loop():
    import asyncio
    loop = asyncio.get_event_loop_policy().new_event_loop()
    yield loop
    loop.close()


@pytest_asyncio.fixture(scope="session")
async def engine():
    """File-based async engine that supports concurrent thread access."""
    if os.path.exists(CONTRACT_DB):
        os.remove(CONTRACT_DB)

    eng = create_async_engine(
        TEST_DATABASE_URL,
        connect_args={"check_same_thread": False, "timeout": 20},
        poolclass=NullPool,
    )

    @event.listens_for(eng.sync_engine, "connect")
    def set_pragma(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys = ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=10000")
        cursor.close()

    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield eng
    await eng.dispose()

    try:
        os.remove(CONTRACT_DB)
    except FileNotFoundError:
        pass


@pytest_asyncio.fixture
async def db(engine):
    """Function-scoped async session backed by the file-based engine."""
    import app.database as db_mod

    TestAsyncSessionLocal = async_sessionmaker(
        engine, expire_on_commit=False, class_=AsyncSession
    )
    original_session_local = db_mod.AsyncSessionLocal
    # auth 中间件用 AsyncSessionLocal.is_ready 判断数据库是否就绪；
    # 直接替换成普通 sessionmaker 会丢失 is_ready，导致所有请求 503。
    # 统一包成 _LazySessionMaker，让整套契约测试共享同一语义。
    contract_session_local = db_mod._LazySessionMaker()
    contract_session_local.configure(TestAsyncSessionLocal)
    db_mod.AsyncSessionLocal = contract_session_local

    session = TestAsyncSessionLocal()

    # 清理所有表数据，确保每个测试从干净状态开始
    try:
        await session.execute(text("PRAGMA foreign_keys = OFF"))
        for table in reversed(Base.metadata.sorted_tables):
            await session.execute(table.delete())
        await session.commit()
    except Exception:
        await session.rollback()
    finally:
        await session.execute(text("PRAGMA foreign_keys = ON"))

    yield session

    try:
        await session.execute(text("PRAGMA foreign_keys = OFF"))
        for table in reversed(Base.metadata.sorted_tables):
            await session.execute(table.delete())
        await session.commit()
        await session.execute(text("PRAGMA foreign_keys = ON"))
    except Exception:
        await session.rollback()
    finally:
        await session.close()
        db_mod.AsyncSessionLocal = original_session_local


@pytest.fixture
def client(db):
    """FastAPI TestClient with file-based DB override."""
    from app.rate_limiter import limiter

    async def override_get_db():
        # 请求结束 commit 共享测试会话：结束其读/写事务，避免后续请求的 auth 中间件
        # 在独立连接上更新 sessions 时被 SQLite 锁住（database is locked）。
        # 用 commit 而非 rollback：rollback 会过期 ORM 对象，后续访问属性会触发同步懒加载。
        try:
            yield db
        finally:
            try:
                await db.commit()
            except Exception:
                try:
                    await db.rollback()
                except Exception:
                    pass

    limiter.enabled = False
    app.dependency_overrides[get_async_db] = override_get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest_asyncio.fixture
async def admin_user(db):
    """Ensure admin user exists."""
    from sqlalchemy import select
    result = await db.execute(
        select(db_models.User).where(db_models.User.username == "admin")
    )
    user = result.scalar_one_or_none()
    if user is None:
        user = db_models.User(
            username="admin",
            password_hash=hash_password("Admin@2024"),
            role="admin",
            status="active",
            must_change_password=False,
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)
    else:
        user.must_change_password = False
        await db.commit()
    return user


@pytest.fixture
def admin_cookies(client, db, admin_user):
    """Login as admin and return cookies."""
    resp = client.post("/api/auth/login", json={
        "username": "admin",
        "password": "Admin@2024",
    })
    assert resp.status_code == 200, f"Admin login failed: {resp.json()}"
    return resp.cookies


@pytest.fixture
def sample_project(client, admin_cookies):
    """Create a sample project via API."""
    resp = client.post("/api/projects/", json={
        "name": "测试项目",
        "base_url": "https://example.com",
    }, cookies=admin_cookies)
    assert resp.status_code == 200, f"Failed to create project: {resp.json()}"
    return resp.json()


@pytest_asyncio.fixture
async def tester_user(db):
    """Create a tester user."""
    from sqlalchemy import select
    result = await db.execute(
        select(db_models.User).where(db_models.User.username == "tester")
    )
    user = result.scalar_one_or_none()
    if user is None:
        user = db_models.User(
            username="tester",
            password_hash=hash_password("Tester@2024"),
            role="tester",
            status="active",
            must_change_password=False,
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)
    return user


@pytest.fixture
def tester_cookies(client, db, tester_user):
    """Login as tester and return cookies."""
    resp = client.post("/api/auth/login", json={
        "username": "tester",
        "password": "Tester@2024",
    })
    assert resp.status_code == 200, f"Tester login failed: {resp.json()}"
    return resp.cookies


@pytest_asyncio.fixture
async def seed_ai_config(db):
    """Seed the AIConfig table with a test row."""
    from app import db_models
    from sqlalchemy import select

    result = await db.execute(
        select(db_models.AIConfig).where(db_models.AIConfig.id == 1)
    )
    row = result.scalar_one_or_none()
    if not row:
        row = db_models.AIConfig(id=1, model='test-model', api_key='', api_base='https://api.example.com/v1', temperature=0.7)
        db.add(row)
        await db.commit()
    yield


# ── 通用夹具：模块与用例（多个契约模块共用） ──────────────

@pytest.fixture
def sample_module(client, admin_cookies, sample_project):
    """在 sample_project 下创建一个模块。"""
    resp = client.post(
        f"/api/projects/{sample_project['id']}/modules",
        json={"project_id": sample_project["id"], "name": "Test Module"},
        cookies=admin_cookies,
    )
    assert resp.status_code == 200
    return resp.json()


@pytest.fixture
def sample_testcase(client, admin_cookies, sample_project, sample_module):
    """在 sample_project / sample_module 下创建一条带步骤的用例。"""
    resp = client.post("/api/testcases/", json={
        "project_id": sample_project["id"],
        "module_id": sample_module["id"],
        "name": "Test Case",
        "steps": [{"step_order": 1, "description": "打开页面", "parsed_result": "url_contains:example"}],
    }, cookies=admin_cookies)
    assert resp.status_code == 200
    return resp.json()


# ── 模块级单例隔离 ──────────────────────────────────────

@pytest.fixture(autouse=True)
def _isolate_runtime_singletons():
    """PUT /api/config/* 会就地修改 app.runtime_config 的模块级单例。

    不还原会污染同一进程内的后续用例（例如自愈 max_retries 默认值被
    上一个用例改成 -1，导致下一个文件里的默认值断言失败）。这里在每个
    用例前快照、结束后原地还原字段值（保持已有引用有效）。
    """
    from app import runtime_config as _rc

    names = ("healing_config", "execution_backend_config", "chat_browse_config")
    snapshots = {
        name: getattr(_rc, name).model_dump()
        for name in names
        if hasattr(_rc, name)
    }
    yield
    for name, data in snapshots.items():
        obj = getattr(_rc, name, None)
        if obj is None:
            continue
        for field, value in data.items():
            try:
                setattr(obj, field, value)
            except Exception:  # pragma: no cover - 只读/校验字段忽略
                pass
@pytest.fixture(autouse=True)
def _reset_gen_runtime_state():
    """隔离 ``app.routers.gen.state`` 的进程内状态，避免跨用例泄漏。

    - 清理会话 / 后台任务 / 取消标记与 061 并发配额计数（泄漏会让后续上传直接 429）
    - 还原被个别用例替换过的 ``state._lock``（曾出现残留 ``None`` / 同步锁，
      导致后续用例报 ``'NoneType' object does not support the asynchronous
      context manager protocol``）
    """
    from app.routers.gen import state as gen_state

    original_lock = gen_state._lock

    def _clear() -> None:
        gen_state._sessions.clear()
        gen_state._gen_tasks.clear()
        gen_state._cancelled_sessions.clear()
        gen_state._active_per_user.clear()
        gen_state._active_global = 0

    _clear()
    yield
    _clear()
    gen_state._lock = original_lock
