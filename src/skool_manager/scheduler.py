"""
scheduler.py — APScheduler setup for Skool Group Manager.

Registers all cron jobs from config.schedule.cron using AsyncIOScheduler.
Job functions are async coroutines from orchestrator/daily_run.py.

Gap #5 — weekdays_only:
  If config.schedule.weekdays_only is True, all cron expressions with a
  wildcard day-of-week field ("*") are modified to "1-5" (Mon–Fri).
  resources_check is always Monday-specific ("0 6 * * 1") and is never
  modified by weekdays_only.

Gap #16 — AsyncIOScheduler:
  Use AsyncIOScheduler (not BackgroundScheduler). Agent coroutines run
  directly in the event loop — no run_in_executor overhead needed.
  coalesce=True + misfire_grace_time=30 on every job to prevent
  double-firing on Railway container restarts.
"""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

if TYPE_CHECKING:
    from skool_manager.config import AppConfig

logger = logging.getLogger(__name__)


def create_scheduler(config: "AppConfig") -> AsyncIOScheduler:
    """Create and configure an AsyncIOScheduler with all cron jobs.

    Args:
        config: Full application config

    Returns:
        Configured but not-yet-started AsyncIOScheduler
    """
    scheduler = AsyncIOScheduler(timezone=config.schedule.timezone)
    _register_jobs(scheduler, config)
    return scheduler


def _register_jobs(scheduler: AsyncIOScheduler, config: "AppConfig") -> None:
    """Register all cron jobs from config.schedule.cron."""
    from skool_manager.orchestrator.daily_run import (
        run_scrape,
        run_morning,
        run_afternoon_1,
        run_afternoon_2,
        run_jap,
        run_eod,
        run_resources,
    )

    cron = config.schedule.cron
    weekdays_only = config.schedule.weekdays_only

    # Map: cron key → (run function, cron string, job id)
    job_definitions = [
        ("scrape",          run_scrape,      cron.get("scrape", "45 7 * * *"),          "job_scrape"),
        ("morning_burst",   run_morning,     cron.get("morning_burst", "0 8 * * *"),     "job_morning"),
        ("afternoon_1",     run_afternoon_1, cron.get("afternoon_1", "0 14 * * *"),      "job_afternoon_1"),
        ("afternoon_2",     run_afternoon_2, cron.get("afternoon_2", "0 16 * * *"),      "job_afternoon_2"),
        ("jap_review",      run_jap,         cron.get("jap_review", "0 17 * * *"),       "job_jap"),
        ("eod_report",      run_eod,         cron.get("eod_report", "0 18 * * *"),       "job_eod"),
        ("resources_check", run_resources,   cron.get("resources_check", "0 6 * * 1"),   "job_resources"),
    ]

    for key, fn, cron_str, job_id in job_definitions:
        # Gap #5: apply weekdays_only modification — but NOT to resources_check
        # (resources_check is already Monday-specific; "1" != "*" so it won't match anyway)
        if weekdays_only and key != "resources_check":
            cron_str = _apply_weekdays_only(cron_str)

        trigger = CronTrigger.from_crontab(cron_str, timezone=config.schedule.timezone)

        scheduler.add_job(
            fn,
            trigger=trigger,
            args=[config],
            id=job_id,
            name=key,
            coalesce=True,
            misfire_grace_time=30,
            replace_existing=True,
        )

        logger.info("scheduler: registered job '%s' with cron '%s'", key, cron_str)


def _apply_weekdays_only(cron_str: str) -> str:
    """Replace wildcard day-of-week field with '1-5' (Mon–Fri).

    Standard cron format: minute hour day-of-month month day-of-week
    Fields are whitespace-separated. The 5th field (index 4) is day-of-week.

    Only replaces '*' — named values (e.g. '1', 'MON', '1-5') are left alone.

    Examples:
        "45 7 * * *"  → "45 7 * * 1-5"
        "0 8 * * *"   → "0 8 * * 1-5"
        "0 6 * * 1"   → "0 6 * * 1"   (unchanged — already specific)
        "0 8 * * 1-5" → "0 8 * * 1-5" (unchanged — already weekdays)
    """
    parts = cron_str.strip().split()
    if len(parts) != 5:
        # Not standard 5-field cron — return unchanged to avoid corruption
        logger.warning("scheduler: unexpected cron format '%s' — weekdays_only not applied", cron_str)
        return cron_str

    dow = parts[4]
    if dow == "*":
        parts[4] = "1-5"
        modified = " ".join(parts)
        logger.debug("scheduler: weekdays_only applied '%s' → '%s'", cron_str, modified)
        return modified

    return cron_str
