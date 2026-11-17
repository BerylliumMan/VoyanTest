"""063：后端代码批量生成接口用例。"""

import pytest_asyncio
from sqlalchemy import select

from app.models.api_test import ApiDefinition
from app.models.project import Project
from app.models.testcase import TestCase
import pytest

from app.services.api_code_cases import bulk_generate_cases, coverage_stats

pytestmark = pytest.mark.asyncio

REQUEST_SCHEMA = {
    "params": [],
    "body": {
        "content_type": "application/json",
        "schema": {"type": "object", "properties": {"name": {"type": "string"}}},
        "example": {"name": "demo"},
    },
}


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


@pytest_asyncio.fixture
async def project_id(db):
    project = Project(name="code-api-cases")
    db.add(project)
    await db.commit()
    await db.refresh(project)
    return project.id


def _patch_settings(monkeypatch, **overrides):
    from types import SimpleNamespace

    from app.config import get_settings

    base = get_settings()
    values = {
        name: getattr(base, name)
        for name in dir(base)
        if not name.startswith("_") and not callable(getattr(base, name, None))
    }
    values.update(overrides)
    monkeypatch.setattr(
        "app.services.api_auto_cases.get_settings",
        lambda: SimpleNamespace(**values),
    )
    monkeypatch.setattr(
        "app.services.api_code_cases.get_settings",
        lambda: SimpleNamespace(**values),
    )


async def _add_definition(db, project_id, path="/users", method="POST"):
    row = ApiDefinition(
        project_id=project_id,
        name=f"{method} {path}",
        method=method,
        path=path,
        source="spring",
        source_file="src/UserController.java",
        extractor="spring_source",
        status="active",
        request_schema=REQUEST_SCHEMA,
        response_schema={},
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row


def _case(project_id, definition_id, *, auto=False):
    spec = {"steps": [], "meta": {"auto_generated": True} if auto else {}}
    return TestCase(
        project_id=project_id,
        name=("AUTO " if auto else "MANUAL ") + str(definition_id),
        status="active",
        case_kind="api",
        api_definition_id=definition_id,
        api_spec=spec,
    )


async def test_coverage_stats(db, project_id):
    d1 = await _add_definition(db, project_id, "/a")
    d2 = await _add_definition(db, project_id, "/b")
    await _add_definition(db, project_id, "/c")
    db.add(_case(project_id, d1.id))
    db.add(_case(project_id, d2.id, auto=True))
    await db.commit()

    stats = await coverage_stats(db, project_id)
    assert stats["total_definitions"] == 3
    assert stats["covered_definitions"] == 2
    assert stats["uncovered_definitions"] == 1
    assert stats["auto_generated_definitions"] == 1
    assert stats["coverage_ratio"] == 0.6667


async def test_missing_generation_and_idempotent(db, project_id, monkeypatch):
    _patch_settings(monkeypatch, api_auto_case_enabled=True, api_auto_case_daily_limit=100)
    d1 = await _add_definition(db, project_id, "/a")
    await _add_definition(db, project_id, "/b")

    first = await bulk_generate_cases(db, project_id=project_id, max_definitions=10)
    await db.commit()
    assert first["definitions_generated"] == 2
    assert first["cases_created"] >= 2

    second = await bulk_generate_cases(db, project_id=project_id, max_definitions=10)
    await db.commit()
    assert second["cases_created"] == 0

    rows = (
        await db.execute(
            select(TestCase).where(TestCase.api_definition_id == d1.id)
        )
    ).scalars().all()
    assert rows
    assert all((c.api_spec or {}).get("meta", {}).get("auto_generated") for c in rows)


async def test_all_preserves_manual_and_regenerates_auto(db, project_id, monkeypatch):
    _patch_settings(monkeypatch, api_auto_case_enabled=True, api_auto_case_daily_limit=100)
    manual_def = await _add_definition(db, project_id, "/manual")
    auto_def = await _add_definition(db, project_id, "/auto")
    db.add(_case(project_id, manual_def.id))
    db.add(_case(project_id, auto_def.id, auto=True))
    await db.commit()

    result = await bulk_generate_cases(
        db, project_id=project_id, mode="all", max_definitions=10
    )
    await db.commit()
    assert result["definitions_generated"] == 1
    manual_cases = (
        await db.execute(
            select(TestCase).where(TestCase.api_definition_id == manual_def.id)
        )
    ).scalars().all()
    assert len(manual_cases) == 1
    auto_cases = (
        await db.execute(
            select(TestCase).where(TestCase.api_definition_id == auto_def.id)
        )
    ).scalars().all()
    assert all((c.api_spec or {}).get("meta", {}).get("auto_generated") for c in auto_cases)


async def test_dry_run_does_not_write(db, project_id, monkeypatch):
    _patch_settings(monkeypatch, api_auto_case_enabled=True, api_auto_case_daily_limit=100)
    await _add_definition(db, project_id, "/a")
    result = await bulk_generate_cases(
        db, project_id=project_id, dry_run=True, max_definitions=10
    )
    await db.commit()
    assert result["estimated_cases"] >= 1
    total = (await db.execute(select(TestCase))).scalars().all()
    assert total == []


async def test_truncated_by_max_definitions(db, project_id, monkeypatch):
    _patch_settings(monkeypatch, api_auto_case_enabled=True, api_auto_case_daily_limit=100)
    for i in range(4):
        await _add_definition(db, project_id, f"/{i}")
    result = await bulk_generate_cases(
        db, project_id=project_id, max_definitions=2
    )
    await db.commit()
    assert result["definitions_selected"] == 2
    assert result["truncated"] is True
    assert result["truncate_reason"] == "max_definitions"


async def test_invalid_mode(db, project_id):
    with pytest.raises(ValueError):
        await bulk_generate_cases(db, project_id=project_id, mode="nope")


async def test_engine_llm_appends_accepted_cases(db, project_id, monkeypatch):
    _patch_settings(monkeypatch, api_auto_case_enabled=True, api_auto_case_daily_limit=100)
    await _add_definition(db, project_id, "/llm")

    async def fake_enhance(db_, definition, base_cases, options=None, **kwargs):
        return (
            [{
                "name": "LLM 边界：name 为空",
                "priority": "high",
                "api_spec": {"steps": [{"request": {"url": "/llm"}, "assertions": []}], "meta": {}},
                "notes": ["LLM 生成"],
                "source": "llm",
            }],
            [],
        )

    monkeypatch.setattr("app.gen.api.llm_cases.enhance_cases_with_llm", fake_enhance)
    result = await bulk_generate_cases(
        db, project_id=project_id, engine="llm", max_definitions=10, max_each=5
    )
    await db.commit()
    assert result["engine"] == "llm"
    names = (await db.execute(select(TestCase.name))).scalars().all()
    assert any("LLM 边界" in n for n in names)


async def test_engine_llm_falls_back_on_error(db, project_id, monkeypatch):
    _patch_settings(monkeypatch, api_auto_case_enabled=True, api_auto_case_daily_limit=100)
    await _add_definition(db, project_id, "/llm-fail")

    async def fake_enhance(db_, definition, base_cases, options=None, **kwargs):
        return [], ["LLM 增强失败: timeout"]

    monkeypatch.setattr("app.gen.api.llm_cases.enhance_cases_with_llm", fake_enhance)
    result = await bulk_generate_cases(
        db, project_id=project_id, engine="llm", max_definitions=10
    )
    await db.commit()
    assert result["cases_created"] >= 1
    assert any("LLM 增强失败" in w for w in result["warnings"])


async def test_engine_llm_dry_run_skips_llm(db, project_id, monkeypatch):
    _patch_settings(monkeypatch, api_auto_case_enabled=True, api_auto_case_daily_limit=100)
    await _add_definition(db, project_id, "/llm-dry")

    async def boom(*args, **kwargs):
        raise AssertionError("dry_run 不应调用 LLM")

    monkeypatch.setattr("app.gen.api.llm_cases.enhance_cases_with_llm", boom)
    result = await bulk_generate_cases(
        db, project_id=project_id, engine="llm", dry_run=True, max_definitions=10
    )
    assert result["engine"] == "llm"
    assert any("dry_run" in w for w in result["warnings"])
