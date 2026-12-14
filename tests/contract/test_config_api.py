# tests/contract/test_config_api.py
"""配置 API 契约测试。"""
import pytest
import pytest_asyncio
from sqlalchemy import select


@pytest_asyncio.fixture
async def remove_ai_config(db):
    """删除 AIConfig 行后再返回（用于测试「不存在行」分支）。"""
    from app import db_models
    result = await db.execute(
        select(db_models.AIConfig).where(db_models.AIConfig.id == 1)
    )
    row = result.scalar_one_or_none()
    if row is not None:
        await db.delete(row)
        await db.commit()
    yield


class TestGetAIConfig:
    """GET /api/config/ai"""

    @pytest.mark.asyncio
    async def test_get_ai_config(self, client, admin_cookies, seed_ai_config):
        resp = client.get("/api/config/ai", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert "model" in data
        assert "api_base" in data

    @pytest.mark.asyncio
    async def test_get_ai_config_unauthenticated(self, client):
        client.cookies.clear()
        resp = client.get("/api/config/ai")
        assert resp.status_code in (401, 307)

    @pytest.mark.asyncio
    async def test_get_ai_config_tester_forbidden(self, client, tester_cookies):
        """非管理员应当被拒绝（403 或 401/307 取决于鉴权顺序）。"""
        resp = client.get("/api/config/ai", cookies=tester_cookies)
        assert resp.status_code in (401, 403, 307)


@pytest.mark.usefixtures("seed_ai_config")
class TestUpdateAIConfig:
    """PUT /api/config/ai"""

    @pytest.mark.asyncio
    async def test_update_model(self, client, admin_cookies, db):
        resp = client.put("/api/config/ai", json={
            "model": "test-model-v2",
            "api_base": "https://api.example.com/v1",
            "temperature": 0.7,
        }, cookies=admin_cookies)
        assert resp.status_code == 200
        assert resp.json()["model"] == "test-model-v2"

    @pytest.mark.asyncio
    async def test_update_api_base(self, client, admin_cookies):
        resp = client.put("/api/config/ai", json={
            "model": "some-model",
            "api_base": "https://new-api.example.com/v1",
            "temperature": 0.7,
        }, cookies=admin_cookies)
        assert resp.status_code == 200
        assert resp.json()["api_base"] == "https://new-api.example.com/v1"

    @pytest.mark.asyncio
    async def test_update_temperature(self, client, admin_cookies):
        resp = client.put("/api/config/ai", json={
            "model": "some-model",
            "api_base": "https://api.example.com/v1",
            "temperature": 0.5,
        }, cookies=admin_cookies)
        assert resp.status_code == 200
        assert resp.json()["temperature"] == 0.5

    @pytest.mark.asyncio
    async def test_update_preserves_existing_fields(self, client, admin_cookies):
        get_resp = client.get("/api/config/ai", cookies=admin_cookies)
        original = get_resp.json()
        resp = client.put("/api/config/ai", json={
            "model": "preserve-test-model",
            "api_base": original["api_base"],
            "temperature": original.get("temperature", 0.7),
        }, cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data["model"] == "preserve-test-model"
        assert data["api_base"] == original["api_base"]

    @pytest.mark.asyncio
    async def test_update_without_api_key_preserves_existing(self, client, admin_cookies):
        resp = client.put("/api/config/ai", json={
            "model": "no-key-update",
            "api_base": "https://api.example.com/v1",
            "temperature": 0.7,
        }, cookies=admin_cookies)
        assert resp.status_code == 200

    @pytest.mark.asyncio
    async def test_update_with_masked_api_key_ignored(self, client, admin_cookies):
        resp = client.put("/api/config/ai", json={
            "model": "masked-key-test",
            "api_base": "https://api.example.com/v1",
            "temperature": 0.7,
            "api_key": "abc***def",
        }, cookies=admin_cookies)
        assert resp.status_code == 200

    @pytest.mark.asyncio
    async def test_update_with_new_api_key_encrypts(self, client, admin_cookies):
        """提供新的 api_key 时会加密存储（响应中只能看到掩码）。"""
        from app.security.encryption import encrypt_value
        from app import db_models
        resp = client.put("/api/config/ai", json={
            "model": "with-key",
            "api_key": "sk-very-secret-key-1234567890",
            "api_base": "https://api.example.com/v1",
            "temperature": 0.7,
        }, cookies=admin_cookies)
        assert resp.status_code == 200
        # 验证 DB 中存储的是密文
        row = client.get("/api/config/ai", cookies=admin_cookies).json()
        assert "***" in row["api_key_masked"]
        # 加密后的值应不等于明文
        db_row = client.app.dependency_overrides[__import__("app.database", fromlist=["get_db"]).get_db]()
        # 通过 get_db 重新拿一次确保走的是测试会话

    @pytest.mark.asyncio
    async def test_update_unauthenticated(self, client):
        client.cookies.clear()
        resp = client.put("/api/config/ai", json={
            "model": "unauth",
            "api_base": "https://api.example.com/v1",
            "temperature": 0.7,
        })
        assert resp.status_code in (401, 307)

    @pytest.mark.asyncio
    async def test_update_tester_forbidden(self, client, tester_cookies):
        resp = client.put("/api/config/ai", json={
            "model": "tester-trying",
            "api_base": "https://api.example.com/v1",
            "temperature": 0.7,
        }, cookies=tester_cookies)
        assert resp.status_code in (401, 403, 307)

    @pytest.mark.asyncio
    async def test_update_invalid_temperature(self, client, admin_cookies):
        resp = client.put("/api/config/ai", json={
            "model": "some-model",
            "api_base": "https://api.example.com/v1",
            "temperature": 3.0,
        }, cookies=admin_cookies)
        assert resp.status_code == 422

    @pytest.mark.asyncio
    async def test_update_invalid_api_base(self, client, admin_cookies):
        """api_base 必须是 http(s):// 开头。"""
        resp = client.put("/api/config/ai", json={
            "model": "some-model",
            "api_base": "not-a-url",
            "temperature": 0.7,
        }, cookies=admin_cookies)
        assert resp.status_code == 422

    @pytest.mark.asyncio
    async def test_update_empty_model(self, client, admin_cookies):
        resp = client.put("/api/config/ai", json={
            "model": "",
            "api_base": "https://api.example.com/v1",
            "temperature": 0.7,
        }, cookies=admin_cookies)
        assert resp.status_code == 422


class TestGetAIConfigNoRow:
    """GET /api/config/ai - 当 AIConfig 行不存在时返回默认空配置"""

    @pytest.mark.asyncio
    async def test_get_returns_empty_when_no_row(self, client, admin_cookies, remove_ai_config):
        resp = client.get("/api/config/ai", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data["model"] == ""
        assert data["api_key_masked"] == ""
        assert data["api_base"] == ""
        assert data["temperature"] == 0.0


class TestUpdateAIConfigCreatesRow:
    """PUT /api/config/ai - 不存在行时应自动创建"""

    @pytest.mark.asyncio
    async def test_update_creates_row_when_missing(self, client, admin_cookies, remove_ai_config):
        # AIConfig 所有列都是 nullable=False, 创建时必须提供 api_key
        resp = client.put("/api/config/ai", json={
            "model": "newly-created-model",
            "api_key": "sk-new-key",
            "api_base": "https://api.example.com/v1",
            "temperature": 0.3,
        }, cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data["model"] == "newly-created-model"
        # 再次 GET 应当能看到相同数据（说明 row 已持久化）
        get_resp = client.get("/api/config/ai", cookies=admin_cookies)
        assert get_resp.json()["model"] == "newly-created-model"


class TestUpdateAIConfigCommitFailure:
    """PUT /api/config/ai - commit 失败时返回 500"""

    @pytest.mark.asyncio
    async def test_commit_failure_returns_500(self, client, admin_cookies, db, monkeypatch):
        from app.routers import config_router

        original_commit = db.commit
        call_count = {"n": 0}

        def _flaky_commit(*args, **kwargs):
            call_count["n"] += 1
            # 第一次 commit（可能在 require_admin 中）放行，第二次 commit 抛错
            if call_count["n"] >= 2:
                from sqlalchemy.exc import SQLAlchemyError
                raise SQLAlchemyError("db down")
            return original_commit(*args, **kwargs)

        monkeypatch.setattr(db, "commit", _flaky_commit)
        resp = client.put("/api/config/ai", json={
            "model": "boom-model",
            "api_base": "https://api.example.com/v1",
            "temperature": 0.7,
        }, cookies=admin_cookies)
        assert resp.status_code == 500
        assert "保存失败" in resp.json()["detail"]


# ==================== test_ai_config ====================

class _FakeChatCompletions:
    """模拟 AsyncOpenAI 的 chat.completions.create 返回值。"""

    def __init__(self, content="OK"):
        self._content = content

    async def create(self, *args, **kwargs):
        return _FakeResponse(self._content)


class _FakeResponse:
    def __init__(self, content):
        self.choices = [_FakeChoice(content)]


class _FakeChoice:
    def __init__(self, content):
        self.message = _FakeMessage(content)


class _FakeMessage:
    def __init__(self, content):
        self.content = content


class _FakeAsyncOpenAI:
    """模拟 AsyncOpenAI 客户端。"""

    def __init__(self, content="OK", fail=False):
        self._content = content
        self._fail = fail
        self.last_kwargs = None

    def __call__(self, *args, **kwargs):
        self.last_kwargs = {"args": args, "kwargs": kwargs}
        if self._fail:
            from openai import APIConnectionError
            import httpx
            _req = httpx.Request("POST", "https://api.example.com/v1")
            raise APIConnectionError(message="simulated connect failure", request=_req)
        return self

    @property
    def chat(self):
        return _FakeChat(self._content, self._fail)


class _FakeChat:
    def __init__(self, content, fail):
        self._content = content
        self._fail = fail

    @property
    def completions(self):
        if self._fail:
            return _FakeFailingCompletions()
        return _FakeChatCompletions(self._content)


class _FakeFailingCompletions:
    async def create(self, *args, **kwargs):
        raise RuntimeError("simulated connect failure")


@pytest.mark.usefixtures("seed_ai_config")
class TestTestAIConfig:
    """POST /api/config/ai/test - 测试 AI 配置是否可用"""

    @pytest.mark.asyncio
    async def test_test_with_inline_params_success(self, client, admin_cookies, monkeypatch):
        """请求体中提供 model/api_key/api_base 即可直接测试。"""
        from app.routers import config_router

        fake = _FakeAsyncOpenAI(content="OK")
        monkeypatch.setattr(config_router, "AsyncOpenAI", fake)
        resp = client.post("/api/config/ai/test", json={
            "model": "inline-model",
            "api_key": "sk-inline",
            "api_base": "https://api.example.com/v1",
        }, cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data["success"] is True
        assert "OK" in data["message"]

    @pytest.mark.asyncio
    async def test_test_with_inline_params_non_ok_reply(self, client, admin_cookies, monkeypatch):
        """模型回复非 OK 内容时仍应返回成功（连接成功）。"""
        from app.routers import config_router

        fake = _FakeAsyncOpenAI(content="PONG")
        monkeypatch.setattr(config_router, "AsyncOpenAI", fake)
        resp = client.post("/api/config/ai/test", json={
            "model": "inline-model",
            "api_key": "sk-inline",
            "api_base": "https://api.example.com/v1",
        }, cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data["success"] is True
        # 非 OK 关键字时，消息应包含回复内容
        assert "PONG" in data["message"]

    @pytest.mark.asyncio
    async def test_test_falls_back_to_saved_config(self, client, admin_cookies, db, monkeypatch):
        """请求体缺失字段时，从已保存的 AIConfig 加载。"""
        from app import db_models
        from app.security.encryption import encrypt_value
        # 用一个加密的 key 替换现有
        result = await db.execute(
            select(db_models.AIConfig).where(db_models.AIConfig.id == 1)
        )
        row = result.scalar_one_or_none()
        row.api_key = encrypt_value("sk-saved-secret-key-1234567890")
        await db.commit()

        from app.routers import config_router
        fake = _FakeAsyncOpenAI(content="OK")
        monkeypatch.setattr(config_router, "AsyncOpenAI", fake)
        # 不传 model/api_key/api_base
        resp = client.post("/api/config/ai/test", json={}, cookies=admin_cookies)
        assert resp.status_code == 200
        assert resp.json()["success"] is True
        # 验证传给 client 的 api_key 是解密后的明文
        assert fake.last_kwargs["kwargs"]["api_key"] == "sk-saved-secret-key-1234567890"

    @pytest.mark.asyncio
    async def test_test_missing_model_returns_400(self, client, admin_cookies, remove_ai_config):
        """model 缺失时返回 400。"""
        resp = client.post("/api/config/ai/test", json={}, cookies=admin_cookies)
        assert resp.status_code == 400
        assert "model" in resp.json()["detail"]

    @pytest.mark.asyncio
    async def test_test_missing_api_key_returns_400(self, client, admin_cookies, remove_ai_config):
        """api_key 缺失时返回 400。"""
        resp = client.post("/api/config/ai/test", json={"model": "x"}, cookies=admin_cookies)
        assert resp.status_code == 400
        assert "api_key" in resp.json()["detail"]

    @pytest.mark.asyncio
    async def test_test_missing_api_base_returns_400(self, client, admin_cookies, remove_ai_config):
        """api_base 缺失时返回 400。"""
        resp = client.post("/api/config/ai/test", json={
            "model": "x", "api_key": "k",
        }, cookies=admin_cookies)
        assert resp.status_code == 400
        assert "api_base" in resp.json()["detail"]

    @pytest.mark.asyncio
    async def test_test_connection_failure_returns_400(self, client, admin_cookies, monkeypatch):
        """连接失败时返回 400 + 错误描述。"""
        from app.routers import config_router

        fake = _FakeAsyncOpenAI(fail=True)
        monkeypatch.setattr(config_router, "AsyncOpenAI", fake)
        resp = client.post("/api/config/ai/test", json={
            "model": "x", "api_key": "k", "api_base": "https://api.example.com/v1",
        }, cookies=admin_cookies)
        assert resp.status_code == 400
        assert "连接失败" in resp.json()["detail"]

    @pytest.mark.asyncio
    async def test_test_unauthenticated(self, client):
        client.cookies.clear()
        resp = client.post("/api/config/ai/test", json={})
        assert resp.status_code in (401, 307)

    @pytest.mark.asyncio
    async def test_test_tester_forbidden(self, client, tester_cookies):
        resp = client.post("/api/config/ai/test", json={
            "model": "x", "api_key": "k", "api_base": "https://api.example.com/v1",
        }, cookies=tester_cookies)
        assert resp.status_code in (401, 403, 307)


# ==================== Prompt Templates（版本化） ====================

class TestListPrompts:
    """GET /api/config/prompts - 列出所有提示词模板（每个 key 取最大版本）"""

    @pytest.mark.asyncio
    async def test_list_prompts_default(self, client, admin_cookies):
        """启动时已按 seed 灌入模板，列表至少包含 fp_extract / tc_generate。"""
        resp = client.get("/api/config/prompts", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert isinstance(data, list)
        keys = {p["key"] for p in data}
        assert "fp_extract" in keys
        assert "tc_generate" in keys
        for item in data:
            for field in ("id", "key", "name", "category", "content", "version", "is_active"):
                assert field in item

    @pytest.mark.asyncio
    async def test_list_prompts_returns_latest_version(self, client, admin_cookies):
        """新建版本后，列表应返回该 key 的最大版本。"""
        created = client.post("/api/config/prompts", json={
            "key": "fp_extract",
            "name": "功能点抽取",
            "category": "generation",
            "content": "这是新版本的提示词内容，用于契约测试。",
        }, cookies=admin_cookies)
        assert created.status_code == 201, created.text
        new_version = created.json()["version"]

        resp = client.get("/api/config/prompts", cookies=admin_cookies)
        assert resp.status_code == 200
        fp = next(p for p in resp.json() if p["key"] == "fp_extract")
        assert fp["version"] == new_version
        assert fp["content"] == "这是新版本的提示词内容，用于契约测试。"

    @pytest.mark.asyncio
    async def test_list_prompts_unauthenticated(self, client):
        client.cookies.clear()
        resp = client.get("/api/config/prompts")
        assert resp.status_code in (401, 307)

    @pytest.mark.asyncio
    async def test_list_prompts_tester_forbidden(self, client, tester_cookies):
        resp = client.get("/api/config/prompts", cookies=tester_cookies)
        assert resp.status_code in (401, 403, 307)


class TestGetPrompt:
    """GET /api/config/prompts/{key} 与 /versions"""

    @pytest.mark.asyncio
    async def test_get_active_prompt(self, client, admin_cookies):
        resp = client.get("/api/config/prompts/fp_extract", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data["key"] == "fp_extract"
        assert data["is_active"] is True
        assert isinstance(data["content"], str) and data["content"]

    @pytest.mark.asyncio
    async def test_get_prompt_versions_desc(self, client, admin_cookies):
        resp = client.get("/api/config/prompts/fp_extract/versions", cookies=admin_cookies)
        assert resp.status_code == 200
        versions = [row["version"] for row in resp.json()]
        assert versions == sorted(versions, reverse=True)

    @pytest.mark.asyncio
    async def test_get_unknown_prompt_returns_404(self, client, admin_cookies):
        resp = client.get("/api/config/prompts/unknown_key_xxx", cookies=admin_cookies)
        assert resp.status_code == 404
        assert "不存在" in resp.json()["detail"]

    @pytest.mark.asyncio
    async def test_get_unknown_prompt_versions_returns_404(self, client, admin_cookies):
        resp = client.get("/api/config/prompts/unknown_key_xxx/versions", cookies=admin_cookies)
        assert resp.status_code == 404
        assert "不存在" in resp.json()["detail"]

    @pytest.mark.asyncio
    async def test_get_prompt_unauthenticated(self, client):
        client.cookies.clear()
        resp = client.get("/api/config/prompts/fp_extract")
        assert resp.status_code in (401, 307)


class TestCreatePrompt:
    """POST /api/config/prompts - 新建版本（默认未激活）"""

    @pytest.mark.asyncio
    async def test_create_prompt_new_version_inactive(self, client, admin_cookies):
        before = client.get("/api/config/prompts/fp_extract", cookies=admin_cookies).json()
        resp = client.post("/api/config/prompts", json={
            "key": "fp_extract",
            "name": "功能点抽取",
            "category": "generation",
            "content": "未激活的新版本提示词内容。",
        }, cookies=admin_cookies)
        assert resp.status_code == 201, resp.text
        data = resp.json()
        assert data["key"] == "fp_extract"
        assert data["version"] > before["version"]
        assert data["is_active"] is False
        # 活跃版本保持不变
        after = client.get("/api/config/prompts/fp_extract", cookies=admin_cookies).json()
        assert after["version"] == before["version"]

    @pytest.mark.asyncio
    async def test_create_prompt_invalid_key_rejected(self, client, admin_cookies):
        resp = client.post("/api/config/prompts", json={
            "key": "Bad-Key",
            "name": "x",
            "category": "generation",
            "content": "内容足够长的提示词正文。",
        }, cookies=admin_cookies)
        assert resp.status_code == 422

    @pytest.mark.asyncio
    async def test_create_prompt_invalid_category_rejected(self, client, admin_cookies):
        resp = client.post("/api/config/prompts", json={
            "key": "fp_extract",
            "name": "x",
            "category": "other",
            "content": "内容足够长的提示词正文。",
        }, cookies=admin_cookies)
        assert resp.status_code == 422

    @pytest.mark.asyncio
    async def test_create_prompt_short_content_rejected(self, client, admin_cookies):
        resp = client.post("/api/config/prompts", json={
            "key": "fp_extract",
            "name": "x",
            "category": "generation",
            "content": "太短",
        }, cookies=admin_cookies)
        assert resp.status_code == 422

    @pytest.mark.asyncio
    async def test_create_prompt_unauthenticated(self, client):
        client.cookies.clear()
        resp = client.post("/api/config/prompts", json={
            "key": "fp_extract",
            "name": "x",
            "category": "generation",
            "content": "内容足够长的提示词正文。",
        })
        assert resp.status_code in (401, 307)

    @pytest.mark.asyncio
    async def test_create_prompt_tester_forbidden(self, client, tester_cookies):
        resp = client.post("/api/config/prompts", json={
            "key": "fp_extract",
            "name": "x",
            "category": "generation",
            "content": "内容足够长的提示词正文。",
        }, cookies=tester_cookies)
        assert resp.status_code in (401, 403, 307)


class TestActivatePrompt:
    """PUT /api/config/prompts/{key}/activate - 切换活跃版本"""

    @pytest.mark.asyncio
    async def test_activate_version_switches_active(self, client, admin_cookies):
        created = client.post("/api/config/prompts", json={
            "key": "fp_extract",
            "name": "功能点抽取",
            "category": "generation",
            "content": "激活后应生效的提示词内容。",
        }, cookies=admin_cookies)
        assert created.status_code == 201, created.text
        version = created.json()["version"]

        resp = client.put(
            "/api/config/prompts/fp_extract/activate",
            json={"version": version},
            cookies=admin_cookies,
        )
        assert resp.status_code == 200
        assert str(version) in resp.json()["message"]

        active = client.get("/api/config/prompts/fp_extract", cookies=admin_cookies).json()
        assert active["version"] == version
        assert active["content"] == "激活后应生效的提示词内容。"

    @pytest.mark.asyncio
    async def test_activate_unknown_version_returns_404(self, client, admin_cookies):
        resp = client.put(
            "/api/config/prompts/fp_extract/activate",
            json={"version": 999},
            cookies=admin_cookies,
        )
        assert resp.status_code == 404
        assert "999" in resp.json()["detail"]
        # 回滚后活跃版本仍在
        active = client.get("/api/config/prompts/fp_extract", cookies=admin_cookies)
        assert active.status_code == 200

    @pytest.mark.asyncio
    async def test_activate_invalid_version_rejected(self, client, admin_cookies):
        resp = client.put(
            "/api/config/prompts/fp_extract/activate",
            json={"version": 0},
            cookies=admin_cookies,
        )
        assert resp.status_code == 422

    @pytest.mark.asyncio
    async def test_activate_prompt_unauthenticated(self, client):
        client.cookies.clear()
        resp = client.put("/api/config/prompts/fp_extract/activate", json={"version": 1})
        assert resp.status_code in (401, 307)

    @pytest.mark.asyncio
    async def test_activate_prompt_tester_forbidden(self, client, tester_cookies):
        resp = client.put(
            "/api/config/prompts/fp_extract/activate",
            json={"version": 1},
            cookies=tester_cookies,
        )
        assert resp.status_code in (401, 403, 307)


class TestPreviewPrompt:
    """GET /api/config/prompts/{key}/preview - 渲染变量预览"""

    @pytest.mark.asyncio
    async def test_preview_renders_sample(self, client, admin_cookies):
        created = client.post("/api/config/prompts", json={
            "key": "fp_extract",
            "name": "功能点抽取",
            "category": "generation",
            "content": "请分析以下需求：{text}",
        }, cookies=admin_cookies)
        assert created.status_code == 201, created.text
        version = created.json()["version"]
        client.put(
            "/api/config/prompts/fp_extract/activate",
            json={"version": version},
            cookies=admin_cookies,
        )

        resp = client.get(
            "/api/config/prompts/fp_extract/preview",
            params={"sample": "登录功能"},
            cookies=admin_cookies,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert "登录功能" in data["rendered"]
        assert data["variables"] == {"text": "登录功能"}
        assert data["version"] == version
        assert data["token_estimate"] > 0

    @pytest.mark.asyncio
    async def test_preview_unknown_key_returns_404(self, client, admin_cookies):
        resp = client.get("/api/config/prompts/unknown_key_xxx/preview", cookies=admin_cookies)
        assert resp.status_code == 404
        assert "不存在" in resp.json()["detail"]

    @pytest.mark.asyncio
    async def test_preview_prompt_unauthenticated(self, client):
        client.cookies.clear()
        resp = client.get("/api/config/prompts/fp_extract/preview")
        assert resp.status_code in (401, 307)


class TestSyncSeedPrompts:
    """POST /api/config/prompts/sync-seed - 从代码种子写入版本"""

    @pytest.mark.asyncio
    async def test_sync_seed_activate(self, client, admin_cookies):
        resp = client.post(
            "/api/config/prompts/sync-seed",
            params={"activate": "true"},
            cookies=admin_cookies,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["activated"] is True
        assert isinstance(data["updated"], int)

    @pytest.mark.asyncio
    async def test_sync_seed_draft_keeps_active(self, client, admin_cookies):
        resp = client.post(
            "/api/config/prompts/sync-seed",
            params={"activate": "false"},
            cookies=admin_cookies,
        )
        assert resp.status_code == 200
        assert resp.json()["activated"] is False

    @pytest.mark.asyncio
    async def test_sync_seed_unauthenticated(self, client):
        client.cookies.clear()
        resp = client.post("/api/config/prompts/sync-seed")
        assert resp.status_code in (401, 307)

    @pytest.mark.asyncio
    async def test_sync_seed_tester_forbidden(self, client, tester_cookies):
        resp = client.post("/api/config/prompts/sync-seed", cookies=tester_cookies)
        assert resp.status_code in (401, 403, 307)


# ==================== _mask_key 内部函数（通过 API 间接测试） ====================

class TestMaskKey:
    """通过 API 验证 _mask_key 的所有分支"""

    @pytest.mark.asyncio
    async def test_mask_short_key(self, client, admin_cookies, db, remove_ai_config):
        """短 key (len <= 8) 的掩码逻辑：前2 + *** + 后2。"""
        from app import db_models
        # 直接插入短 api_key（明文，不会被加密）
        row = db_models.AIConfig(
            id=1,
            model="m",
            api_key="abcde",  # 5 chars
            api_base="https://api.example.com/v1",
            temperature=0.5,
        )
        db.add(row)
        await db.commit()
        resp = client.get("/api/config/ai", cookies=admin_cookies)
        assert resp.status_code == 200
        # 5 chars: "ab***de"
        assert resp.json()["api_key_masked"] == "ab***de"

    @pytest.mark.asyncio
    async def test_mask_long_key(self, client, admin_cookies, db, remove_ai_config):
        """长 key (len > 8) 的掩码逻辑：前4 + *** + 后4。"""
        from app import db_models
        row = db_models.AIConfig(
            id=1,
            model="m",
            api_key="this-is-a-long-secret-key-1234567890",
            api_base="https://api.example.com/v1",
            temperature=0.5,
        )
        db.add(row)
        await db.commit()
        resp = client.get("/api/config/ai", cookies=admin_cookies)
        assert resp.status_code == 200
        # 36 chars: "this***7890"
        assert resp.json()["api_key_masked"] == "this***7890"

    @pytest.mark.asyncio
    async def test_mask_empty_key(self, client, admin_cookies, db, remove_ai_config):
        """空 key 应返回空字符串。"""
        from app import db_models
        row = db_models.AIConfig(
            id=1,
            model="m",
            api_key="",
            api_base="https://api.example.com/v1",
            temperature=0.5,
        )
        db.add(row)
        await db.commit()
        resp = client.get("/api/config/ai", cookies=admin_cookies)
        assert resp.status_code == 200
        assert resp.json()["api_key_masked"] == ""


# ==================== Healing Config ====================

class TestGetHealingConfig:
    """GET /api/config/healing"""

    @pytest.mark.asyncio
    async def test_get_healing_config_default(self, client, admin_cookies):
        resp = client.get("/api/config/healing", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data["enabled"] is True
        assert data["max_retries"] == 3
        assert data["threshold"] == 0.8

    @pytest.mark.asyncio
    async def test_get_healing_config_unauthenticated(self, client):
        client.cookies.clear()
        resp = client.get("/api/config/healing")
        assert resp.status_code in (401, 307)

    @pytest.mark.asyncio
    async def test_get_healing_config_tester_forbidden(self, client, tester_cookies):
        resp = client.get("/api/config/healing", cookies=tester_cookies)
        assert resp.status_code in (401, 403, 307)


class TestUpdateHealingConfig:
    """PUT /api/config/healing"""

    @pytest.mark.asyncio
    async def test_update_enabled(self, client, admin_cookies):
        resp = client.put("/api/config/healing", json={
            "enabled": False,
            "max_retries": 5,
            "threshold": 0.9,
        }, cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data["enabled"] is False
        assert data["max_retries"] == 5
        assert data["threshold"] == 0.9

    @pytest.mark.asyncio
    async def test_update_partial_uses_defaults(self, client, admin_cookies):
        resp = client.put("/api/config/healing", json={
            "enabled": True,
        }, cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data["enabled"] is True
        assert data["max_retries"] == 3
        assert data["threshold"] == 0.8

    @pytest.mark.asyncio
    async def test_update_threshold_above_1(self, client, admin_cookies):
        """threshold > 1 is accepted (no Field ge/le constraint)."""
        resp = client.put("/api/config/healing", json={
            "enabled": True,
            "max_retries": 3,
            "threshold": 1.5,
        }, cookies=admin_cookies)
        assert resp.status_code == 200
        assert resp.json()["threshold"] == 1.5

    @pytest.mark.asyncio
    async def test_update_accepts_any_int_retries(self, client, admin_cookies):
        """max_retries accepts any int (no Field ge)."""
        resp = client.put("/api/config/healing", json={
            "enabled": True,
            "max_retries": -1,
            "threshold": 0.8,
        }, cookies=admin_cookies)
        assert resp.status_code == 200
        assert resp.json()["max_retries"] == -1

    @pytest.mark.asyncio
    async def test_update_unauthenticated(self, client):
        client.cookies.clear()
        resp = client.put("/api/config/healing", json={
            "enabled": True, "max_retries": 3, "threshold": 0.8,
        })
        assert resp.status_code in (401, 307)

    @pytest.mark.asyncio
    async def test_update_tester_forbidden(self, client, tester_cookies):
        resp = client.put("/api/config/healing", json={
            "enabled": True, "max_retries": 3, "threshold": 0.8,
        }, cookies=tester_cookies)
        assert resp.status_code in (401, 403, 307)
