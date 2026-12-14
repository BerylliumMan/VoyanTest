# tests/contract/test_config_extended.py
"""配置 API 扩展契约测试 — 自愈配置 / 提示词管理 / 认证。"""
from __future__ import annotations

import pytest


pytestmark = pytest.mark.contract


class TestHealingConfig:
    """GET/PUT /api/config/healing"""

    @pytest.mark.asyncio
    async def test_get_healing_config(self, client, admin_cookies):
        """GET 返回默认自愈配置。"""
        resp = client.get("/api/config/healing", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data["enabled"] is True
        assert data["max_retries"] == 3
        assert data["threshold"] == 0.8

    @pytest.mark.asyncio
    async def test_update_healing_config(self, client, admin_cookies):
        """PUT 更新 max_retries → 新的配置生效。"""
        resp = client.put(
            "/api/config/healing",
            json={"enabled": True, "max_retries": 5, "threshold": 0.9},
            cookies=admin_cookies,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["max_retries"] == 5
        assert data["threshold"] == 0.9
        assert data["enabled"] is True

        # 验证持久化
        get_resp = client.get("/api/config/healing", cookies=admin_cookies)
        assert get_resp.json() == data


class TestConfigPrompts:
    """GET /api/config/prompts & 版本切换"""

    @pytest.mark.asyncio
    async def test_prompts_list(self, client, admin_cookies):
        """GET 返回模板列表，至少包含 fp_extract 和 tc_generate。"""
        resp = client.get("/api/config/prompts", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert isinstance(data, list)
        keys = {p["key"] for p in data}
        assert "fp_extract" in keys
        assert "tc_generate" in keys
        for item in data:
            for field in ("key", "name", "category", "content", "version", "is_active"):
                assert field in item

    @pytest.mark.asyncio
    async def test_activate_prompt_version(self, client, admin_cookies):
        """新建版本（默认未激活）后切换为活跃版本。"""
        created = client.post("/api/config/prompts", json={
            "key": "fp_extract",
            "name": "功能点抽取",
            "category": "generation",
            "content": "CUSTOM CONTENT FOR ACTIVATE TEST",
        }, cookies=admin_cookies)
        assert created.status_code == 201, created.text
        version = created.json()["version"]
        assert created.json()["is_active"] is False

        activate_resp = client.put(
            "/api/config/prompts/fp_extract/activate",
            json={"version": version},
            cookies=admin_cookies,
        )
        assert activate_resp.status_code == 200
        active = client.get("/api/config/prompts/fp_extract", cookies=admin_cookies).json()
        assert active["version"] == version
        assert active["content"] == "CUSTOM CONTENT FOR ACTIVATE TEST"


class TestConfigAuth:
    """配置端点认证验证"""

    @pytest.mark.asyncio
    async def test_config_unauthenticated(self, client):
        """未认证访问配置端点 → 401。"""
        resp = client.get("/api/config/healing")
        assert resp.status_code in (401, 307)
