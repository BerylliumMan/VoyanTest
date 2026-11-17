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


def test_code_and_surface_matching():
    from app.services.impact_areas import match_code_pattern, match_surface

    assert match_code_pattern("src/pages/Users.tsx", "src/pages/*.tsx")
    assert match_code_pattern("src/services/user/a.ts", "src/services/user/")
    assert not match_code_pattern("src/pages/Home.tsx", "src/pages/Users.tsx")
    assert match_surface("/users", "/users")
    assert match_surface("/users/42", "/users/:id")
    assert match_surface("/reports/42", "/reports/*")
    assert not match_surface("/health", "/users")


def test_extract_case_surfaces():
    from types import SimpleNamespace
    from app.services.impact_areas import extract_case_surfaces

    api = SimpleNamespace(case_kind="api", api_spec={"steps": [{"request": {"url": "http://x:8002/health?x=1"}}]}, steps=[])
    assert extract_case_surfaces(api) == {"/health"}
    ui = SimpleNamespace(case_kind="ui", api_spec=None, steps=[
        SimpleNamespace(structured_step={"action": "goto", "value": "http://x/users"}),
        SimpleNamespace(structured_step={"action": "click", "target_name": "新建"}),
    ])
    assert extract_case_surfaces(ui) == {"/users"}


@pytest.mark.asyncio
async def test_preview_selects_only_matched_cases(db):
    from app import db_models
    from app.models.impact import ImpactArea
    from app.services.impact_areas import preview_impact

    project = db_models.Project(name="p68", description="")
    db.add(project)
    await db.flush()
    case_users = db_models.TestCase(project_id=project.id, name="users page", case_kind="ui", status="active")
    case_health = db_models.TestCase(project_id=project.id, name="health api", case_kind="api", status="active")
    db.add_all([case_users, case_health])
    await db.flush()
    db.add(db_models.TestStep(case_id=case_users.id, step_order=1, description="打开",
                              structured_step={"action": "goto", "value": "http://x/users"}))
    case_health.api_spec = {"steps": [{"request": {"url": "http://x/health"}}]}
    db.add(ImpactArea(project_id=project.id, name="用户模块",
                      code_patterns=["src/pages/Users.tsx"], surface_patterns=["/users"]))
    await db.commit()
    result = await preview_impact(db, project.id, ["src/pages/Users.tsx", "src/shared/utils.ts"])
    assert result["case_ids"] == [case_users.id]
    assert result["unmatched"] == ["src/shared/utils.ts"]
