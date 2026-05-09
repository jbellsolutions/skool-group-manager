"""
orchestrator/daily_run.py — Named entry points for each APScheduler cron job.

Each function is a thin wrapper that calls hermes.dispatch() with the correct trigger.
The scheduler registers these functions directly.

Schedule reference (from config.schedule.cron):
  scrape:          07:45 — scrape_agent
  morning_burst:   08:00 — content + engagement + recruiting (concurrent)
  afternoon_1:     14:00 — content_agent (afternoon drop)
  afternoon_2:     16:00 — content_agent (afternoon drop)
  jap_review:      17:00 — jap_agent
  eod_report:      18:00 — eod_agent
  resources_check: 06:00 Monday — resources_agent
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from skool_manager.config import GroupConfig

logger = logging.getLogger(__name__)


async def run_scrape(config: "GroupConfig") -> None:
    """07:45 — Scrape Skool members + activity, merge into DB."""
    from skool_manager.orchestrator.hermes import dispatch
    result = await dispatch(config, "scrape")
    _log_result("scrape", result)


async def run_morning(config: "GroupConfig") -> None:
    """08:00 — Morning burst: content + engagement + recruiting."""
    from skool_manager.orchestrator.hermes import dispatch
    result = await dispatch(config, "morning")
    _log_result("morning", result)


async def run_afternoon_1(config: "GroupConfig") -> None:
    """14:00 — Afternoon content post (drop 1)."""
    from skool_manager.orchestrator.hermes import dispatch
    result = await dispatch(config, "afternoon")
    _log_result("afternoon_1", result)


async def run_afternoon_2(config: "GroupConfig") -> None:
    """16:00 — Afternoon content post (drop 2)."""
    from skool_manager.orchestrator.hermes import dispatch
    result = await dispatch(config, "afternoon")
    _log_result("afternoon_2", result)


async def run_jap(config: "GroupConfig") -> None:
    """17:00 — JAP stall detection + coaching nudges."""
    from skool_manager.orchestrator.hermes import dispatch
    result = await dispatch(config, "jap_review")
    _log_result("jap_review", result)


async def run_eod(config: "GroupConfig") -> None:
    """18:00 — EOD bucket-apply + Slack report."""
    from skool_manager.orchestrator.hermes import dispatch
    result = await dispatch(config, "eod_report")
    _log_result("eod_report", result)


async def run_resources(config: "GroupConfig") -> None:
    """06:00 Monday — Resource link health-check."""
    from skool_manager.orchestrator.hermes import dispatch
    result = await dispatch(config, "resources_check")
    _log_result("resources_check", result)


def _log_result(job_name: str, result: dict) -> None:
    """Log job completion status."""
    status = result.get("status", "unknown")
    if status == "success":
        logger.info("scheduled job '%s' completed: %s", job_name, status)
    elif status == "partial":
        failed = result.get("failed_agents", [])
        logger.warning("scheduled job '%s' partial: failed=%s", job_name, failed)
    else:
        error = result.get("error", "")
        logger.error("scheduled job '%s' failed: %s", job_name, error)
