import pytest
import pytest_asyncio


@pytest_asyncio.fixture
async def db():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    import app.db_models  # noqa: F401
    from app.database import Base

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        yield session
    await engine.dispose()


@pytest.mark.asyncio
async def test_stop_and_pause_flags(db):
    from app.services import control_store

    await control_store.request_pause(db, 1)
    assert await control_store.is_pause_requested(db, 1) is True
    await control_store.clear_pause(db, 1)
    assert await control_store.is_pause_requested(db, 1) is False
    await control_store.request_stop(db, 1)
    assert await control_store.is_stop_requested(db, 1) is True
