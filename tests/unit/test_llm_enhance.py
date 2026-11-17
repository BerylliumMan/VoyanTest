import pytest
import pytest_asyncio

from app.models.project import Project
from app.models.testcase import TestCase
from app.models.ui_page import UiPage, UiPageCaseLink
from app.services import failure_diagnosis, llm_json, ui_impact
from core.cdp_converter import _validate_llm_steps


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
async def test_llm_json_parse_and_fallback(monkeypatch):
    assert llm_json._parse('```json\n{"a":1}\n```') == {"a": 1}

    async def boom(*args, **kwargs):
        raise RuntimeError("model down")

    monkeypatch.setattr("app.gen.model_client.call_model", boom)
    with pytest.raises(llm_json.LLMUnavailable):
        await llm_json.call_json("sys", {}, retries=0)


def test_validate_llm_steps_requires_goto_and_recorded_selector():
    events = [{"event_type": "click", "selector": "#ok"}]
    ok = _validate_llm_steps([
        {"action": "goto", "value": "http://x"},
        {"action": "click", "selector": "#ok"},
    ], events)
    assert len(ok) == 2
    assert _validate_llm_steps([{"action": "click", "selector": "#no"}], events) == []
    bad_selector = _validate_llm_steps([
        {"action": "goto", "value": "http://x"},
        {"action": "click", "selector": "#no"},
    ], events)
    assert len(bad_selector) == 1


@pytest.mark.asyncio
async def test_impact_llm_suggestion_and_confidence(db, monkeypatch):
    project = Project(name="llm-impact")
    db.add(project)
    await db.commit()
    await db.refresh(project)
    page = UiPage(project_id=project.id, route="/users", name="Users", component_path="./pages/Users",
                  status="active", elements=[{"name": "新建用户"}])
    db.add(page)
    await db.commit()
    await db.refresh(page)
    case = TestCase(project_id=project.id, name="用户页", case_kind="ui", status="active")
    db.add(case)
    await db.commit()
    await db.refresh(case)
    db.add(UiPageCaseLink(page_id=page.id, case_id=case.id, source="gen"))
    await db.commit()

    async def fake_json(system, payload, **kwargs):
        return [{"page_id": page.id, "confidence": 0.85, "reason": "共享组件被用户页引用"}]

    monkeypatch.setattr("app.services.llm_json.call_json", fake_json)
    preview = await ui_impact.preview_impact(db, project.id, ["src/shared/utils.ts"])
    assert preview["case_ids"] == []
    assert preview["llm"]["used"] is True
    assert preview["llm"]["pages"][0]["confidence"] == 0.85
    assert preview["llm"]["case_ids"] == [case.id]


@pytest.mark.asyncio
async def test_diagnosis_fallback_and_llm(monkeypatch):
    class Run:
        id = 1
        case_id = 2
        display_name = "x"
        failure_kind = "locator"
        failure_reason = "元素不存在"
        report_path = None
        log_path = None
        failure_screenshot = None

    async def unavailable(*args, **kwargs):
        raise llm_json.LLMUnavailable("down")

    monkeypatch.setattr("app.services.llm_json.call_json", unavailable)
    fallback = await failure_diagnosis.diagnose_run(Run())
    assert fallback["source"] == "rules"
    assert fallback["category"] == "locator"

    async def fake_json(*args, **kwargs):
        return {"category": "product_defect", "summary": "按钮失效", "root_cause": "接口 500",
                "suggestions": ["查日志"], "confidence": 0.9, "needs_human": False}

    monkeypatch.setattr("app.services.llm_json.call_json", fake_json)
    result = await failure_diagnosis.diagnose_run(Run())
    assert result["source"] == "llm"
    assert result["category"] == "product_defect"
