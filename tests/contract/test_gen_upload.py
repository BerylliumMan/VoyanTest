# tests/contract/test_gen_upload.py
"""``POST /api/gen/upload`` 契约测试。

覆盖目标:
- 文件类型校验(扩展名白名单 + 魔术字节)
- 鉴权要求
- 正常上传主路径(md/png/jpg/jpeg/pdf/docx)
- 多文件上传、project_id 透传
- 失败分析(mocks two_phase_analyze 返回 error)
- _update_db_session 副作用(写入 GenFunctionalPoint/GenTestCase)
"""
from __future__ import annotations

import asyncio
import io
import json
import time
from unittest.mock import patch

import pytest
from sqlalchemy import select

from app import db_models
from app.routers.gen import state
from app.gen import models as gen_models


# ==================== 辅助:等待后台 asyncio 任务完成 ====================

@pytest.fixture(autouse=True)
def _reset_gen_state():
    """每个用例前后清空 gen 进程内状态（会话/任务/取消标记/并发配额）。

    ``POST /api/gen/upload`` 现在用 ``asyncio.create_task`` 跑分析，并把配额
    计数放在进程内（061）。用例之间若残留计数，后续上传会直接 429。
    """

    def _clear() -> None:
        state._sessions.clear()
        state._gen_tasks.clear()
        state._cancelled_sessions.clear()
        state._active_per_user.clear()
        state._active_global = 0

    _clear()
    yield
    _clear()


async def _wait_terminal(client, db, session_id, cookies=None, timeout=20.0):
    """轮询状态接口与 DB 行，直到后台分析任务落库完成。

    内存态先于 ``_update_db`` 变成终态，所以要同时确认 DB 行也已更新。
    """
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        resp = client.get(f"/api/gen/status/{session_id}", cookies=cookies)
        if resp.status_code == 200:
            last = resp.json().get("status")
        await db.rollback()  # 结束读事务，避免读到旧快照
        row = (await db.execute(
            select(db_models.GenSession).where(db_models.GenSession.id == session_id)
        )).scalar_one_or_none()
        if last in ("completed", "failed", "cancelled") and row is not None and row.status == last:
            return last
        await asyncio.sleep(0.05)
    raise AssertionError(f"会话 {session_id} 未在 {timeout}s 内进入终态（最后状态={last}）")


# ==================== Mock LLM 分析 ====================

def _mock_analyzer_success(monkeypatch, fps=None, tcs=None, captured=None):
    """Mock app.gen.analyzer,使其返回成功的 functional_points + test_cases。

    后台任务里是 ``await extract_multi_file_content(...)`` 与
    ``await two_phase_analyze(...)``,且全部以关键字参数调用,所以打桩必须是
    async 且接受 ``*args/**kwargs``。
    """
    fps = fps or [
        gen_models.FunctionalPoint(id=1, module="登录", name="用户登录", description="描述", category="正向"),
        gen_models.FunctionalPoint(id=2, module="登录", name="错误密码", description="描述2", category="反向"),
    ]
    tcs = tcs or [
        gen_models.TestCase(test_case_id="TC-1", module="登录", title="登录成功",
                            preconditions="用户已注册", test_steps="1. 输入账号 2. 输入密码",
                            expected_result="登录成功", priority="高"),
        gen_models.TestCase(test_case_id="TC-2", module="登录", title="登录失败",
                            preconditions="用户已注册", test_steps="1. 输入账号 2. 输入错误密码",
                            expected_result="提示错误", priority="中"),
    ]
    from app.gen import analyzer

    async def _fake_extract(*args, **kwargs):
        return ("combined text", None, [], [])

    async def _fake_analyze(*args, **kwargs):
        if captured is not None:
            captured["prompts"] = kwargs.get("prompts") or {}
        return {
            "functional_points": fps,
            "test_cases": tcs,
            "warnings": [],
            "error": None,
        }

    monkeypatch.setattr(analyzer, "extract_multi_file_content", _fake_extract)
    monkeypatch.setattr(analyzer, "two_phase_analyze", _fake_analyze)


def _mock_analyzer_failure(monkeypatch, error_msg="分析失败"):
    from app.gen import analyzer

    async def _fake_extract(*args, **kwargs):
        return ("combined text", None, [], [])

    async def _fake_analyze(*args, **kwargs):
        return {
            "functional_points": [],
            "test_cases": [],
            "warnings": [error_msg],
            "error": "llm_error",
        }

    monkeypatch.setattr(analyzer, "extract_multi_file_content", _fake_extract)
    monkeypatch.setattr(analyzer, "two_phase_analyze", _fake_analyze)


def _mock_analyzer_raises(monkeypatch):
    from app.gen import analyzer

    async def _explode(*args, **kwargs):
        raise RuntimeError("mock analysis exception")

    monkeypatch.setattr(analyzer, "extract_multi_file_content", _explode)
    monkeypatch.setattr(analyzer, "two_phase_analyze", _explode)


def _build_upload_files(filename, content_bytes):
    """构造 (filename, content, content_type) 三元组用于 multipart upload。"""
    return (filename, io.BytesIO(content_bytes), "application/octet-stream")


# ==================== 文件 ====================

class TestUploadAuth:
    """未登录访问必须 401。"""

    @pytest.mark.asyncio
    async def test_upload_unauthenticated_returns_401(self, client):
        files = {"files": _build_upload_files("a.md", b"# hello")}
        resp = client.post("/api/gen/upload", files=files)
        assert resp.status_code == 401


class TestUploadValidation:
    """参数校验与文件类型校验。"""

    @pytest.mark.asyncio
    async def test_upload_no_files_field_returns_422(self, client, admin_cookies):
        """完全不传 files 字段,FastAPI 校验层会先于业务代码返回 422。"""
        resp = client.post("/api/gen/upload", cookies=admin_cookies)
        assert resp.status_code == 422

    @pytest.mark.asyncio
    async def test_check_extension_and_magic_bytes_helpers(self):
        """_check_extension / _check_magic_bytes 辅助函数直接覆盖。"""
        from app.routers.gen.upload import _check_extension, _check_magic_bytes
        from fastapi import HTTPException

        assert _check_extension("a.md") == ".md"
        with pytest.raises(HTTPException):
            _check_extension("a.exe")
        _check_magic_bytes(b"hello", ".md")
        _check_magic_bytes(b"\x89PNG\r\n\x1a\nxxx", ".png")
        with pytest.raises(HTTPException):
            _check_magic_bytes(b"not a png", ".png")

    @pytest.mark.asyncio
    async def test_upload_unsupported_extension(self, client, admin_cookies):
        files = {"files": _build_upload_files("virus.exe", b"random")}
        resp = client.post(
            "/api/gen/upload",
            files=files,
            data={"project_description": "x"},
            cookies=admin_cookies,
        )
        assert resp.status_code == 400
        assert "不支持" in resp.json()["detail"]

    @pytest.mark.asyncio
    async def test_upload_png_with_text_content_rejected(self, client, admin_cookies):
        """扩展名是 .png 但魔术字节不是 PNG 头,必须拒绝。"""
        files = {"files": _build_upload_files("fake.png", b"this is not a png")}
        resp = client.post(
            "/api/gen/upload",
            files=files,
            data={"project_description": "x"},
            cookies=admin_cookies,
        )
        assert resp.status_code == 400
        assert "扩展名" in resp.json()["detail"] or "魔术" in resp.json()["detail"] or "不匹配" in resp.json()["detail"]

    @pytest.mark.asyncio
    async def test_upload_jpg_with_pdf_content_rejected(self, client, admin_cookies):
        files = {"files": _build_upload_files("fake.jpg", b"%PDF-1.4\nfake")}
        resp = client.post(
            "/api/gen/upload",
            files=files,
            data={"project_description": "x"},
            cookies=admin_cookies,
        )
        assert resp.status_code == 400


class TestUploadSuccess:
    """各种允许的文件类型都应该被接受。"""

    @pytest.mark.parametrize("filename,content", [
        ("doc.md", b"# title\n\ncontent"),
        ("image.png", b"\x89PNG\r\n\x1a\n" + b"fake png body"),
        ("photo.jpg", b"\xff\xd8\xff\xe0" + b"fake jpg body"),
        ("photo.jpeg", b"\xff\xd8\xff\xdb" + b"fake jpeg body"),
        ("spec.pdf", b"%PDF-1.4\n%fake pdf body"),
        ("spec.docx", b"PK\x03\x04" + b"fake docx body"),
    ])
    @pytest.mark.asyncio
    async def test_upload_single_file_all_types(self, client, admin_cookies, monkeypatch,
                                          db, filename, content):
        _mock_analyzer_success(monkeypatch)

        files = {"files": _build_upload_files(filename, content)}
        resp = client.post(
            "/api/gen/upload",
            files=files,
            data={"project_description": "测试需求"},
            cookies=admin_cookies,
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert "session_id" in data
        assert data["status"] == "analyzing"

        # 后台任务跑完后,DB 中应已写入 GenSession + GenFunctionalPoint + GenTestCase
        session_id = data["session_id"]
        assert await _wait_terminal(client, db, session_id, admin_cookies) == "completed"

        record_result = await db.execute(
            select(db_models.GenSession).where(db_models.GenSession.id == session_id)
        )
        record = record_result.scalar_one_or_none()
        assert record is not None
        assert record.status == "completed"
        assert record.test_cases_count == 2
        assert record.functional_points_count == 2

        # 数据库里也应已落库
        fps_result = await db.execute(
            select(db_models.GenFunctionalPoint).where(
                db_models.GenFunctionalPoint.session_id == session_id
            )
        )
        db_fps = fps_result.scalars().all()
        tcs_result = await db.execute(
            select(db_models.GenTestCase).where(
                db_models.GenTestCase.session_id == session_id
            )
        )
        db_tcs = tcs_result.scalars().all()
        assert len(db_fps) == 2
        assert len(db_tcs) == 2
        assert {tc.test_case_id for tc in db_tcs} == {"TC-1", "TC-2"}

    @pytest.mark.asyncio
    async def test_upload_multiple_files(self, client, admin_cookies, monkeypatch, db):
        _mock_analyzer_success(monkeypatch)

        files = [
            ("files", _build_upload_files("a.md", b"# a\ncontent a")),
            ("files", _build_upload_files("b.md", b"# b\ncontent b")),
            ("files", _build_upload_files("c.png", b"\x89PNG\r\n\x1a\nbody")),
        ]
        resp = client.post(
            "/api/gen/upload",
            files=files,
            data={"project_description": "多文件"},
            cookies=admin_cookies,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "analyzing"

        assert await _wait_terminal(client, db, data["session_id"], admin_cookies) == "completed"

        # 校验 DB 中 filenames JSON 解析后包含 3 个
        record_result = await db.execute(
            select(db_models.GenSession).where(
                db_models.GenSession.id == data["session_id"]
            )
        )
        record = record_result.scalar_one_or_none()
        assert record is not None
        assert json.loads(record.filenames) == ["a.md", "b.md", "c.png"]

    @pytest.mark.asyncio
    async def test_upload_with_project_id(self, client, admin_cookies, monkeypatch, db, sample_project):
        _mock_analyzer_success(monkeypatch)

        pid = sample_project["id"]
        files = {"files": _build_upload_files("a.md", b"# content")}
        resp = client.post(
            "/api/gen/upload",
            files=files,
            data={"project_description": "带项目", "project_id": str(pid)},
            cookies=admin_cookies,
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "analyzing"
        assert await _wait_terminal(
            client, db, resp.json()["session_id"], admin_cookies
        ) == "completed"

    @pytest.mark.asyncio
    async def test_upload_filename_fallback_when_none(self):
        from app.routers.gen.upload import _check_extension
        from fastapi import HTTPException

        with pytest.raises(HTTPException):
            _check_extension("")


class TestUploadAnalysisFailure:
    """分析失败时的状态更新。"""

    @pytest.mark.asyncio
    async def test_upload_analysis_error_marks_failed(self, client, admin_cookies, monkeypatch, db):
        _mock_analyzer_failure(monkeypatch, error_msg="LLM 调用超时")

        files = {"files": _build_upload_files("a.md", b"# content")}
        resp = client.post(
            "/api/gen/upload",
            files=files,
            data={"project_description": ""},
            cookies=admin_cookies,
        )
        assert resp.status_code == 200
        sid = resp.json()["session_id"]
        assert await _wait_terminal(client, db, sid, admin_cookies) == "failed"

        record_result = await db.execute(
            select(db_models.GenSession).where(db_models.GenSession.id == sid)
        )
        record = record_result.scalar_one_or_none()
        assert record is not None
        assert record.status == "failed"
        assert "LLM 调用超时" in (record.error_message or "")

    @pytest.mark.asyncio
    async def test_upload_analysis_raises_exception(self, client, admin_cookies, monkeypatch, db):
        _mock_analyzer_raises(monkeypatch)

        files = {"files": _build_upload_files("a.md", b"# content")}
        resp = client.post(
            "/api/gen/upload",
            files=files,
            data={"project_description": ""},
            cookies=admin_cookies,
        )
        assert resp.status_code == 200
        sid = resp.json()["session_id"]
        assert await _wait_terminal(client, db, sid, admin_cookies) == "failed"

        record_result = await db.execute(
            select(db_models.GenSession).where(db_models.GenSession.id == sid)
        )
        record = record_result.scalar_one_or_none()
        assert record.status == "failed"
        assert "mock analysis exception" in (record.error_message or "")

    @pytest.mark.asyncio
    async def test_upload_analysis_warnings_recorded(self, client, admin_cookies, monkeypatch, db):
        """成功但带 warnings 时,warnings 写入 error_message。"""
        from app.gen import analyzer

        fps = [gen_models.FunctionalPoint(id=1, module="M", name="n", description="d", category="c")]
        tcs = [gen_models.TestCase(test_case_id="TC-1", module="M", title="t",
                                   preconditions="", test_steps="", expected_result="", priority="中")]

        async def _fake_extract(*args, **kwargs):
            return ("text", None, [], [])

        async def _fake_analyze(*args, **kwargs):
            return {
                "functional_points": fps,
                "test_cases": tcs,
                "warnings": ["模型输出被截断"],
                "error": None,
            }

        monkeypatch.setattr(analyzer, "extract_multi_file_content", _fake_extract)
        monkeypatch.setattr(analyzer, "two_phase_analyze", _fake_analyze)

        files = {"files": _build_upload_files("a.md", b"# content")}
        resp = client.post(
            "/api/gen/upload",
            files=files,
            cookies=admin_cookies,
        )
        assert resp.status_code == 200
        sid = resp.json()["session_id"]
        assert await _wait_terminal(client, db, sid, admin_cookies) == "completed"

        record_result = await db.execute(
            select(db_models.GenSession).where(db_models.GenSession.id == sid)
        )
        record = record_result.scalar_one_or_none()
        assert record.status == "completed"
        assert "截断" in (record.error_message or "")


class TestUploadPromptTemplates:
    """PromptTemplate 自定义模板在分析时被读取。"""

    @pytest.mark.asyncio
    async def test_upload_uses_custom_prompt_template(self, client, admin_cookies, monkeypatch, db):
        from app.gen import analyzer

        captured = {}

        async def _fake_extract(*args, **kwargs):
            return ("text", None, [], [])

        async def fake_two_phase(*args, **kwargs):
            captured["prompts"] = kwargs.get("prompts") or {}
            return {
                "functional_points": [gen_models.FunctionalPoint(id=1, module="M", name="n",
                                                                  description="d", category="c")],
                "test_cases": [gen_models.TestCase(test_case_id="TC-1", module="M", title="t",
                                                   preconditions="", test_steps="",
                                                   expected_result="", priority="中")],
                "warnings": [],
                "error": None,
            }

        monkeypatch.setattr(analyzer, "extract_multi_file_content", _fake_extract)
        monkeypatch.setattr(analyzer, "two_phase_analyze", fake_two_phase)

        # 写一个自定义模板（版本化模型：key + version 唯一，is_active 决定是否生效）。
        # 应用启动时会按 seed 灌入默认模板，所以优先覆盖已存在的活跃版本。
        tpl = (await db.execute(
            select(db_models.PromptTemplate).where(
                db_models.PromptTemplate.key == "fp_extract",
                db_models.PromptTemplate.is_active.is_(True),
            )
        )).scalars().first()
        if tpl is None:
            tpl = db_models.PromptTemplate(
                key="fp_extract",
                name="功能点抽取",
                category="generation",
                content="CUSTOM FP PROMPT",
                version=1,
                is_active=True,
            )
            db.add(tpl)
        else:
            tpl.content = "CUSTOM FP PROMPT"
        await db.commit()

        files = {"files": _build_upload_files("a.md", b"# x")}
        resp = client.post(
            "/api/gen/upload",
            files=files,
            cookies=admin_cookies,
        )
        assert resp.status_code == 200
        sid = resp.json()["session_id"]
        assert await _wait_terminal(client, db, sid, admin_cookies) == "completed"

        assert "fp_extract" in captured["prompts"]
        # resolve_prompt_for_agent 返回渲染后的字符串
        assert captured["prompts"]["fp_extract"] == "CUSTOM FP PROMPT"
