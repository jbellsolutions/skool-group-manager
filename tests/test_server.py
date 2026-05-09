"""
tests/test_server.py — Tests for FastAPI routes.

Covers:
  - GET /health: always returns 200 {"ok": true}
  - POST /trigger: auth enforcement, valid triggers, invalid trigger 400
  - POST /call-notes: auth enforcement, empty body 400, dispatches correctly
  - GET /status: no auth, returns expected shape
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient


# ---------------------------------------------------------------------------
# App fixture
# ---------------------------------------------------------------------------


def _make_app(monkeypatch, webhook_secret: str | None = None) -> tuple[FastAPI, MagicMock]:
    """Create a test FastAPI app with registered routes and a mock config."""
    if webhook_secret is not None:
        monkeypatch.setenv("WEBHOOK_SECRET", webhook_secret)
    else:
        monkeypatch.delenv("WEBHOOK_SECRET", raising=False)

    config = MagicMock()
    config.group.name = "Test Group"
    config.group.slug = "test-group"
    config.vault.member_log_path = "vault/data/test-members.md"
    config.schedule.timezone = "America/New_York"

    from skool_manager.server import register_routes

    app = FastAPI()
    register_routes(app, config)
    return app, config


@pytest.fixture
def client_no_auth(monkeypatch):
    """TestClient with no WEBHOOK_SECRET set (dev mode — auth disabled)."""
    app, config = _make_app(monkeypatch, webhook_secret=None)
    return TestClient(app)


@pytest.fixture
def client_with_auth(monkeypatch):
    """TestClient with WEBHOOK_SECRET=test-secret-123."""
    app, config = _make_app(monkeypatch, webhook_secret="test-secret-123")
    return TestClient(app)


# ---------------------------------------------------------------------------
# GET /health
# ---------------------------------------------------------------------------


class TestHealth:
    def test_returns_200(self, client_no_auth):
        response = client_no_auth.get("/health")
        assert response.status_code == 200

    def test_returns_ok_true(self, client_no_auth):
        response = client_no_auth.get("/health")
        data = response.json()
        assert data["ok"] is True

    def test_returns_service_name(self, client_no_auth):
        response = client_no_auth.get("/health")
        assert response.json()["service"] == "skool-group-manager"

    def test_health_no_auth_required(self, client_with_auth):
        """Health check must succeed even with auth enabled and no header."""
        response = client_with_auth.get("/health")
        assert response.status_code == 200


# ---------------------------------------------------------------------------
# POST /trigger — auth
# ---------------------------------------------------------------------------


class TestTriggerAuth:
    def test_no_auth_set_allows_unauthenticated_request(self, client_no_auth):
        """When WEBHOOK_SECRET is unset, /trigger accepts requests without header."""
        with patch(
            "skool_manager.orchestrator.hermes.dispatch",
            new=AsyncMock(return_value={"status": "success"}),
        ):
            response = client_no_auth.post(
                "/trigger", json={"trigger": "scrape"}
            )
            assert response.status_code == 200

    def test_wrong_secret_returns_401(self, client_with_auth):
        response = client_with_auth.post(
            "/trigger",
            json={"trigger": "scrape"},
            headers={"X-Webhook-Secret": "wrong-secret"},
        )
        assert response.status_code == 401

    def test_missing_secret_returns_401(self, client_with_auth):
        response = client_with_auth.post(
            "/trigger",
            json={"trigger": "scrape"},
        )
        assert response.status_code == 401

    def test_correct_secret_allows_request(self, client_with_auth):
        with patch(
            "skool_manager.orchestrator.hermes.dispatch",
            new=AsyncMock(return_value={"status": "success"}),
        ):
            response = client_with_auth.post(
                "/trigger",
                json={"trigger": "scrape"},
                headers={"X-Webhook-Secret": "test-secret-123"},
            )
            assert response.status_code == 200


# ---------------------------------------------------------------------------
# POST /trigger — routing
# ---------------------------------------------------------------------------


class TestTriggerRouting:
    def _post(self, client, trigger: str, payload: dict | None = None) -> dict:
        body: dict = {"trigger": trigger}
        if payload:
            body["payload"] = payload
        response = client.post("/trigger", json=body)
        return response

    def test_valid_trigger_returns_200(self, client_no_auth):
        with patch(
            "skool_manager.orchestrator.hermes.dispatch",
            new=AsyncMock(return_value={"status": "success"}),
        ):
            resp = self._post(client_no_auth, "scrape")
            assert resp.status_code == 200

    def test_response_contains_trigger_and_status(self, client_no_auth):
        with patch(
            "skool_manager.orchestrator.hermes.dispatch",
            new=AsyncMock(return_value={"status": "success"}),
        ):
            resp = self._post(client_no_auth, "morning")
            data = resp.json()
            assert data["trigger"] == "morning"
            assert "status" in data

    def test_invalid_trigger_returns_400(self, client_no_auth):
        resp = self._post(client_no_auth, "nonexistent-agent")
        assert resp.status_code == 400

    @pytest.mark.parametrize("trigger", [
        "scrape", "morning", "afternoon", "jap_review",
        "eod_report", "resources_check", "call_notes", "all",
    ])
    def test_all_valid_triggers_accepted(self, client_no_auth, trigger):
        with patch(
            "skool_manager.orchestrator.hermes.dispatch",
            new=AsyncMock(return_value={"status": "success"}),
        ):
            resp = self._post(client_no_auth, trigger)
            assert resp.status_code == 200, f"trigger '{trigger}' returned {resp.status_code}"

    def test_agent_exception_returns_failed_not_500(self, client_no_auth):
        """If the agent raises, server should return 200 with status=failed (not 500)."""
        with patch(
            "skool_manager.orchestrator.hermes.dispatch",
            new=AsyncMock(side_effect=RuntimeError("browser crashed")),
        ):
            resp = self._post(client_no_auth, "scrape")
            assert resp.status_code == 200
            data = resp.json()
            assert data["status"] == "failed"
            assert "browser crashed" in data.get("error", "")


# ---------------------------------------------------------------------------
# POST /call-notes
# ---------------------------------------------------------------------------


class TestCallNotes:
    def test_empty_text_returns_400(self, client_no_auth):
        response = client_no_auth.post("/call-notes", json={"text": ""})
        assert response.status_code == 400

    def test_whitespace_only_text_returns_400(self, client_no_auth):
        response = client_no_auth.post("/call-notes", json={"text": "   "})
        assert response.status_code == 400

    def test_valid_text_returns_200(self, client_no_auth):
        with patch(
            "skool_manager.orchestrator.hermes.dispatch",
            new=AsyncMock(return_value={"status": "success"}),
        ):
            response = client_no_auth.post(
                "/call-notes", json={"text": "John Doe attended the call today."}
            )
            assert response.status_code == 200

    def test_call_notes_dispatches_with_correct_trigger(self, client_no_auth):
        """Must dispatch 'call_notes' trigger with text in payload."""
        captured_trigger = []
        captured_payload = []

        async def mock_dispatch(config, trigger, payload=None):
            captured_trigger.append(trigger)
            captured_payload.append(payload)
            return {"status": "success"}

        with patch("skool_manager.orchestrator.hermes.dispatch", side_effect=mock_dispatch):
            client_no_auth.post(
                "/call-notes",
                json={"text": "Alice attended. Goals set: 3."},
            )

        assert captured_trigger == ["call_notes"]
        assert captured_payload[0]["text"] == "Alice attended. Goals set: 3."

    def test_call_notes_auth_required_when_secret_set(self, client_with_auth):
        response = client_with_auth.post(
            "/call-notes",
            json={"text": "Test notes."},
        )
        assert response.status_code == 401

    def test_call_notes_auth_passes_with_correct_secret(self, client_with_auth):
        with patch(
            "skool_manager.orchestrator.hermes.dispatch",
            new=AsyncMock(return_value={"status": "success"}),
        ):
            response = client_with_auth.post(
                "/call-notes",
                json={"text": "John attended."},
                headers={"X-Webhook-Secret": "test-secret-123"},
            )
            assert response.status_code == 200


# ---------------------------------------------------------------------------
# GET /status
# ---------------------------------------------------------------------------


class TestStatus:
    def test_returns_200(self, client_no_auth):
        response = client_no_auth.get("/status")
        assert response.status_code == 200

    def test_returns_expected_shape(self, client_no_auth):
        response = client_no_auth.get("/status")
        data = response.json()
        assert "date" in data
        assert "agents" in data
        assert "dm_counter" in data
        assert "members_db" in data

    def test_status_no_auth_required(self, client_with_auth):
        """GET /status is read-only and must work without auth header."""
        response = client_with_auth.get("/status")
        assert response.status_code == 200

    def test_dm_counter_has_count(self, client_no_auth):
        response = client_no_auth.get("/status")
        dm = response.json()["dm_counter"]
        assert "count" in dm
        assert isinstance(dm["count"], int)

    def test_agents_has_expected_keys(self, client_no_auth):
        response = client_no_auth.get("/status")
        agents = response.json()["agents"]
        expected = [
            "scrape-agent", "content-agent", "engagement-agent",
            "recruiting-agent", "jap-agent", "eod-agent", "resources-agent",
        ]
        for agent in expected:
            assert agent in agents, f"Missing agent key: {agent}"

    def test_not_run_agents_show_ran_today_false(self, client_no_auth):
        """Fresh run — none of the agents have run files. All should be not_run."""
        response = client_no_auth.get("/status")
        agents = response.json()["agents"]
        for name, info in agents.items():
            assert info.get("ran_today") is False, f"{name} should not have run yet"
            assert info.get("status") == "not_run"
