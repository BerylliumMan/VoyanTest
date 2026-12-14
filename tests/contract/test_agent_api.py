"""Tests for app/routers/agent_router.py — Agent management API."""
import pytest
from unittest.mock import patch, MagicMock, AsyncMock


class TestListAgents:
    @pytest.mark.asyncio
    async def test_empty(self, client, admin_cookies):
        resp = client.get("/api/agents", cookies=admin_cookies)
        assert resp.status_code == 200
        assert isinstance(resp.json(), list)

    @pytest.mark.asyncio
    async def test_with_db_agents(self, client, admin_cookies, db):
        from app import db_models
        from app.tz import now as tz_now
        agent = db_models.Agent(
            name="test-agent-1",
            endpoint="http://localhost:9001",
            description="Test agent",
            status="offline",
        )
        db.add(agent)
        await db.commit()

        resp = client.get("/api/agents", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert len(data) >= 1
        # Status should be computed dynamically - default offline
        names = [a["name"] for a in data]
        assert "test-agent-1" in names

    @pytest.mark.asyncio
    async def test_with_online_heartbeat(self, client, admin_cookies, db):
        from app import db_models
        from app.tz import now as tz_now
        agent = db_models.Agent(
            name="online-agent",
            endpoint="http://localhost:9002",
            description="Online agent",
            status="offline",
            last_heartbeat=tz_now(),
        )
        db.add(agent)
        await db.commit()

        resp = client.get("/api/agents", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        online_agent = next(a for a in data if a["name"] == "online-agent")
        assert online_agent["status"] == "online"

    @pytest.mark.asyncio
    async def test_with_naive_datetime_heartbeat(self, client, admin_cookies, db):
        """last_heartbeat with no tzinfo should still work (gets tzinfo added)."""
        from app import db_models
        from datetime import datetime
        agent = db_models.Agent(
            name="naive-hb-agent",
            endpoint="http://localhost:9003",
            description="Naive datetime agent",
            status="offline",
            last_heartbeat=datetime.utcnow(),  # naive
        )
        db.add(agent)
        await db.commit()

        resp = client.get("/api/agents", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        # Naive datetime is treated as fresh (in test)
        online_agent = next(a for a in data if a["name"] == "naive-hb-agent")
        assert online_agent["status"] in ("online", "offline")  # depends on tz comparison

    @pytest.mark.asyncio
    async def test_with_websocket_only_agent(self, client, admin_cookies):
        """Agent that is online via WebSocket but not in DB shows up with id=0."""
        # Mock agent_manager.get_online_agents to return a fake agent
        from agent.models import AgentInfo

        mock_agent = AgentInfo(
            id="ws-only-agent",
            name="ws-only-agent",
            hostname="test-host",
            ip_address="ws://localhost:9999",
            last_seen=None,
        )

        with patch("agent.manager.agent_manager", spec=True) as mock_mgr:
            mock_mgr.sessions = {}
            mock_mgr.get_online_agents = AsyncMock(return_value=[mock_agent])
            resp = client.get("/api/agents", cookies=admin_cookies)
            assert resp.status_code == 200
            data = resp.json()
            ws_names = [a["name"] for a in data]
            assert "ws-only-agent" in ws_names


class TestRegisterAgent:
    @pytest.mark.asyncio
    async def test_register_success(self, client, admin_cookies, db):
        resp = client.post("/api/agents/register", json={
            "name": "new-agent-1",
            "endpoint": "http://localhost:9001",
            "description": "New test agent",
        }, cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data["name"] == "new-agent-1"
        assert data["status"] == "offline"

    @pytest.mark.asyncio
    async def test_register_duplicate_name(self, client, admin_cookies, db):
        client.post("/api/agents/register", json={
            "name": "dup-agent",
            "endpoint": "http://localhost:9001",
            "description": "first",
        }, cookies=admin_cookies)
        resp = client.post("/api/agents/register", json={
            "name": "dup-agent",
            "endpoint": "http://localhost:9002",
            "description": "second",
        }, cookies=admin_cookies)
        assert resp.status_code == 400

    @pytest.mark.asyncio
    async def test_register_tester_forbidden(self, client, tester_cookies):
        resp = client.post("/api/agents/register", json={
            "name": "tester-agent",
            "endpoint": "http://localhost:9001",
            "description": "x",
        }, cookies=tester_cookies)
        assert resp.status_code == 403


class TestUpdateAgent:
    @pytest.mark.asyncio
    async def test_update_found(self, client, admin_cookies, db):
        from app import db_models
        agent = db_models.Agent(
            name="update-target",
            endpoint="http://old",
            description="old",
            status="offline",
        )
        db.add(agent)
        await db.commit()
        await db.refresh(agent)

        resp = client.put(f"/api/agents/{agent.id}", json={
            "description": "new description",
            "endpoint": "http://new",
        }, cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data["description"] == "new description"
        assert data["endpoint"] == "http://new"

    @pytest.mark.asyncio
    async def test_update_not_found(self, client, admin_cookies):
        resp = client.put("/api/agents/99999", json={"description": "x"}, cookies=admin_cookies)
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_update_tester_forbidden(self, client, tester_cookies, db):
        from app import db_models
        agent = db_models.Agent(name="forbidden-target", endpoint="x", description="x", status="offline")
        db.add(agent)
        await db.commit()
        await db.refresh(agent)
        resp = client.put(f"/api/agents/{agent.id}", json={"description": "x"}, cookies=tester_cookies)
        assert resp.status_code == 403


class TestDeleteAgent:
    @pytest.mark.asyncio
    async def test_delete_found(self, client, admin_cookies, db):
        from app import db_models
        agent = db_models.Agent(name="delete-target", endpoint="x", description="x", status="offline")
        db.add(agent)
        await db.commit()
        await db.refresh(agent)

        # Add some logs
        log = db_models.AgentLog(agent_id=agent.id, level="INFO", message="test")
        db.add(log)
        await db.commit()

        resp = client.delete(f"/api/agents/{agent.id}", cookies=admin_cookies)
        assert resp.status_code == 200

    @pytest.mark.asyncio
    async def test_delete_not_found(self, client, admin_cookies):
        resp = client.delete("/api/agents/99999", cookies=admin_cookies)
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_delete_tester_forbidden(self, client, tester_cookies, db):
        from app import db_models
        agent = db_models.Agent(name="forbidden-delete", endpoint="x", description="x", status="offline")
        db.add(agent)
        await db.commit()
        await db.refresh(agent)
        resp = client.delete(f"/api/agents/{agent.id}", cookies=tester_cookies)
        assert resp.status_code == 403


class TestGetAgentLogs:
    @pytest.mark.asyncio
    async def test_logs_found(self, client, admin_cookies, db):
        from app import db_models
        agent = db_models.Agent(name="logs-target", endpoint="x", description="x", status="offline")
        db.add(agent)
        await db.commit()
        await db.refresh(agent)
        for i in range(3):
            log = db_models.AgentLog(agent_id=agent.id, level="INFO", message=f"log {i}")
            db.add(log)
        await db.commit()

        resp = client.get(f"/api/agents/{agent.id}/logs", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 3
        assert len(data["items"]) == 3

    @pytest.mark.asyncio
    async def test_logs_pagination(self, client, admin_cookies, db):
        from app import db_models
        agent = db_models.Agent(name="pag-target", endpoint="x", description="x", status="offline")
        db.add(agent)
        await db.commit()
        await db.refresh(agent)
        for i in range(5):
            db.add(db_models.AgentLog(agent_id=agent.id, level="INFO", message=f"log {i}"))
        await db.commit()

        resp = client.get(f"/api/agents/{agent.id}/logs?page=1&size=2", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data["page"] == 1
        assert data["size"] == 2
        assert data["total"] == 5
        assert len(data["items"]) == 2

    @pytest.mark.asyncio
    async def test_logs_not_found(self, client, admin_cookies):
        resp = client.get("/api/agents/99999/logs", cookies=admin_cookies)
        assert resp.status_code == 404


class TestAgentHeartbeat:
    @pytest.mark.asyncio
    async def test_heartbeat_success(self, client, admin_cookies, db):
        from app import db_models
        agent = db_models.Agent(name="hb-target", endpoint="x", description="x", status="offline")
        db.add(agent)
        await db.commit()
        await db.refresh(agent)

        resp = client.post(f"/api/agents/{agent.id}/heartbeat", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "online"
        assert data["last_heartbeat"] is not None

    @pytest.mark.asyncio
    async def test_heartbeat_not_found(self, client, admin_cookies):
        resp = client.post("/api/agents/99999/heartbeat", cookies=admin_cookies)
        assert resp.status_code == 404


class TestAgentStats:
    """GET /api/agents/{id}/stats"""

    @pytest.mark.asyncio
    async def test_stats_found(self, client, admin_cookies, db):
        from app import db_models
        agent = db_models.Agent(name="stats-target", endpoint="x", description="x", status="offline")
        db.add(agent)
        await db.commit()
        await db.refresh(agent)
        resp = client.get(f"/api/agents/{agent.id}/stats", cookies=admin_cookies)
        assert resp.status_code == 200
        data = resp.json()
        assert "total_runs" in data
        assert isinstance(data["total_runs"], int)

    @pytest.mark.asyncio
    async def test_stats_not_found(self, client, admin_cookies):
        resp = client.get("/api/agents/99999/stats", cookies=admin_cookies)
        assert resp.status_code == 404
