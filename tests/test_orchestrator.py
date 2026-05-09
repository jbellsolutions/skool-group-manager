"""
tests/test_orchestrator.py — Tests for orchestrator dispatch routing and scheduler.

Covers:
  - scheduler._apply_weekdays_only: cron field modification rules
  - hermes.dispatch: routing to correct agent, unknown trigger error handling
  - Morning burst structure: returns content/engagement/recruiting keys
  - Full sequence structure: returns all 6 step keys
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


# ---------------------------------------------------------------------------
# _apply_weekdays_only
# ---------------------------------------------------------------------------


class TestApplyWeekdaysOnly:
    def test_replaces_wildcard_dow(self):
        from skool_manager.scheduler import _apply_weekdays_only

        assert _apply_weekdays_only("45 7 * * *") == "45 7 * * 1-5"
        assert _apply_weekdays_only("0 8 * * *") == "0 8 * * 1-5"
        assert _apply_weekdays_only("0 18 * * *") == "0 18 * * 1-5"

    def test_leaves_specific_dow_unchanged(self):
        from skool_manager.scheduler import _apply_weekdays_only

        # resources_check — Monday only
        assert _apply_weekdays_only("0 6 * * 1") == "0 6 * * 1"

    def test_leaves_already_weekday_range_unchanged(self):
        from skool_manager.scheduler import _apply_weekdays_only

        assert _apply_weekdays_only("0 8 * * 1-5") == "0 8 * * 1-5"

    def test_leaves_named_day_unchanged(self):
        from skool_manager.scheduler import _apply_weekdays_only

        assert _apply_weekdays_only("0 8 * * MON-FRI") == "0 8 * * MON-FRI"

    def test_non_standard_cron_returned_unchanged(self):
        """6-field cron (with seconds) should be returned as-is with a warning."""
        from skool_manager.scheduler import _apply_weekdays_only

        six_field = "0 45 7 * * *"
        # 6 fields — not standard 5-field; should return unchanged
        assert _apply_weekdays_only(six_field) == six_field

    def test_preserves_other_fields(self):
        from skool_manager.scheduler import _apply_weekdays_only

        result = _apply_weekdays_only("30 9 15 6 *")
        # Only field[4] ('*') should change to '1-5'
        assert result == "30 9 15 6 1-5"


# ---------------------------------------------------------------------------
# hermes.dispatch — routing tests
# ---------------------------------------------------------------------------


def _make_config():
    """Return a minimal mock config for dispatch tests."""
    config = MagicMock()
    config.group.name = "Test Group"
    config.group.slug = "test-group"
    config.schedule.timezone = "America/New_York"
    config.schedule.weekdays_only = False
    return config


class TestHermesDispatch:
    def test_unknown_trigger_returns_failed(self):
        from skool_manager.orchestrator.hermes import dispatch

        config = _make_config()
        result = asyncio.run(
            dispatch(config, "totally-unknown-trigger")
        )
        assert result["status"] == "failed"
        assert "unknown" in result.get("error", "").lower() or "Unknown" in result.get("error", "")

    def test_scrape_trigger_calls_scrape_agent(self):
        from skool_manager.orchestrator.hermes import dispatch

        config = _make_config()
        mock_result = {"status": "success", "agent": "scrape"}

        with patch(
            "skool_manager.orchestrator.hermes._run_scrape",
            new=AsyncMock(return_value=mock_result),
        ) as mock_run:
            result = asyncio.run(
                dispatch(config, "scrape")
            )
            mock_run.assert_called_once_with(config)
            assert result["status"] == "success"

    def test_morning_trigger_calls_run_morning(self):
        from skool_manager.orchestrator.hermes import dispatch

        config = _make_config()
        mock_result = {
            "status": "success",
            "trigger": "morning",
            "content": {},
            "engagement": {},
            "recruiting": {},
        }

        with patch(
            "skool_manager.orchestrator.hermes._run_morning",
            new=AsyncMock(return_value=mock_result),
        ) as mock_run:
            result = asyncio.run(
                dispatch(config, "morning")
            )
            mock_run.assert_called_once_with(config)
            assert result["status"] == "success"

    def test_afternoon_trigger_calls_content_agent(self):
        from skool_manager.orchestrator.hermes import dispatch

        config = _make_config()
        mock_result = {"status": "success", "trigger": "afternoon"}

        with patch(
            "skool_manager.orchestrator.hermes._run_afternoon",
            new=AsyncMock(return_value=mock_result),
        ) as mock_run:
            result = asyncio.run(
                dispatch(config, "afternoon")
            )
            mock_run.assert_called_once_with(config)

    def test_jap_review_trigger(self):
        from skool_manager.orchestrator.hermes import dispatch

        config = _make_config()
        mock_result = {"status": "success"}

        with patch(
            "skool_manager.orchestrator.hermes._run_jap",
            new=AsyncMock(return_value=mock_result),
        ) as mock_run:
            result = asyncio.run(
                dispatch(config, "jap_review")
            )
            mock_run.assert_called_once_with(config)

    def test_eod_report_trigger(self):
        from skool_manager.orchestrator.hermes import dispatch

        config = _make_config()
        mock_result = {"status": "success"}

        with patch(
            "skool_manager.orchestrator.hermes._run_eod",
            new=AsyncMock(return_value=mock_result),
        ) as mock_run:
            result = asyncio.run(
                dispatch(config, "eod_report")
            )
            mock_run.assert_called_once_with(config)

    def test_resources_check_trigger(self):
        from skool_manager.orchestrator.hermes import dispatch

        config = _make_config()
        mock_result = {"status": "success"}

        with patch(
            "skool_manager.orchestrator.hermes._run_resources",
            new=AsyncMock(return_value=mock_result),
        ) as mock_run:
            result = asyncio.run(
                dispatch(config, "resources_check")
            )
            mock_run.assert_called_once_with(config)

    def test_call_notes_trigger_with_payload(self):
        from skool_manager.orchestrator.hermes import dispatch

        config = _make_config()
        mock_result = {"status": "success", "trigger": "call_notes"}
        payload = {"text": "John Doe attended the call today."}

        with patch(
            "skool_manager.orchestrator.hermes._run_call_recap",
            new=AsyncMock(return_value=mock_result),
        ) as mock_run:
            result = asyncio.run(
                dispatch(config, "call_notes", payload=payload)
            )
            mock_run.assert_called_once_with(config, payload)

    def test_all_trigger_calls_full_sequence(self):
        from skool_manager.orchestrator.hermes import dispatch

        config = _make_config()
        mock_result = {"status": "success", "trigger": "all"}

        with patch(
            "skool_manager.orchestrator.hermes._run_full_sequence",
            new=AsyncMock(return_value=mock_result),
        ) as mock_run:
            result = asyncio.run(
                dispatch(config, "all")
            )
            mock_run.assert_called_once_with(config)

    def test_dispatch_catches_agent_exceptions(self):
        """If an agent raises, dispatch should return {status: failed}."""
        from skool_manager.orchestrator.hermes import dispatch

        config = _make_config()

        with patch(
            "skool_manager.orchestrator.hermes._run_scrape",
            new=AsyncMock(side_effect=RuntimeError("Playwright crash")),
        ):
            result = asyncio.run(
                dispatch(config, "scrape")
            )
            assert result["status"] == "failed"
            assert "Playwright crash" in result.get("error", "")


# ---------------------------------------------------------------------------
# _run_morning: concurrent structure
# ---------------------------------------------------------------------------


class TestRunMorning:
    def test_morning_returns_all_three_agent_results(self):
        """Morning burst must return content, engagement, and recruiting keys."""
        from skool_manager.orchestrator.hermes import _run_morning

        config = _make_config()

        content_result = {"status": "success", "post": "test post"}
        engagement_result = {"status": "success", "dms_sent": 3}
        recruiting_result = {"status": "success", "outreach_sent": 5}

        with (
            patch("skool_manager.orchestrator.hermes._run_morning") as _,
            patch(
                "skool_manager.agents.content_agent.run",
                new=AsyncMock(return_value=content_result),
            ),
            patch(
                "skool_manager.agents.engagement_agent.run",
                new=AsyncMock(return_value=engagement_result),
            ),
            patch(
                "skool_manager.agents.recruiting_agent.run",
                new=AsyncMock(return_value=recruiting_result),
            ),
        ):
            result = asyncio.run(
                _run_morning(config)
            )

        assert "content" in result
        assert "engagement" in result
        assert "recruiting" in result
        assert result["trigger"] == "morning"

    def test_morning_tolerates_one_agent_failing(self):
        """If one agent raises, morning burst should still return all keys."""
        from skool_manager.orchestrator.hermes import _run_morning

        config = _make_config()

        with (
            patch(
                "skool_manager.agents.content_agent.run",
                new=AsyncMock(side_effect=RuntimeError("content failed")),
            ),
            patch(
                "skool_manager.agents.engagement_agent.run",
                new=AsyncMock(return_value={"status": "success"}),
            ),
            patch(
                "skool_manager.agents.recruiting_agent.run",
                new=AsyncMock(return_value={"status": "success"}),
            ),
        ):
            result = asyncio.run(
                _run_morning(config)
            )

        # Morning burst uses return_exceptions=True — exceptions are normalized
        assert "content" in result
        assert result["content"].get("status") == "failed"
        assert "content failed" in result["content"].get("error", "")


# ---------------------------------------------------------------------------
# _run_full_sequence: step coverage
# ---------------------------------------------------------------------------


class TestRunFullSequence:
    def test_full_sequence_runs_all_six_steps(self):
        """Full sequence must run scrape, morning, afternoon×2, jap, eod in order."""
        from skool_manager.orchestrator.hermes import _run_full_sequence

        config = _make_config()
        ok = {"status": "success"}

        with (
            patch("skool_manager.orchestrator.hermes._run_scrape", new=AsyncMock(return_value=ok)),
            patch("skool_manager.orchestrator.hermes._run_morning", new=AsyncMock(return_value=ok)),
            patch("skool_manager.orchestrator.hermes._run_afternoon", new=AsyncMock(return_value=ok)),
            patch("skool_manager.orchestrator.hermes._run_jap", new=AsyncMock(return_value=ok)),
            patch("skool_manager.orchestrator.hermes._run_eod", new=AsyncMock(return_value=ok)),
        ):
            result = asyncio.run(
                _run_full_sequence(config)
            )

        assert result["trigger"] == "all"
        assert "scrape" in result
        assert "morning" in result
        assert "afternoon_1" in result
        assert "afternoon_2" in result
        assert "jap" in result
        assert "eod" in result

    def test_full_sequence_marks_partial_on_failure(self):
        from skool_manager.orchestrator.hermes import _run_full_sequence

        config = _make_config()
        ok = {"status": "success"}
        fail = {"status": "failed", "error": "boom"}

        with (
            patch("skool_manager.orchestrator.hermes._run_scrape", new=AsyncMock(return_value=fail)),
            patch("skool_manager.orchestrator.hermes._run_morning", new=AsyncMock(return_value=ok)),
            patch("skool_manager.orchestrator.hermes._run_afternoon", new=AsyncMock(return_value=ok)),
            patch("skool_manager.orchestrator.hermes._run_jap", new=AsyncMock(return_value=ok)),
            patch("skool_manager.orchestrator.hermes._run_eod", new=AsyncMock(return_value=ok)),
        ):
            result = asyncio.run(
                _run_full_sequence(config)
            )

        assert result["status"] == "partial"
        assert "scrape" in result.get("failed_agents", [])
