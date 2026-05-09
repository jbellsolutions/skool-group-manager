"""
orchestrator/hermes.py — Central agent dispatcher for Skool Group Manager.

Ported from SuperAgent's skool_group_hermes.py and adapted for standalone use.
Hermes routes triggers to the correct agent and manages the daily run sequence.

Trigger types:
  - "scrape"          → scrape_agent (collect members + activity)
  - "morning"         → run_morning() — content + engagement + recruiting (concurrent)
  - "afternoon"       → content_agent (afternoon post drop)
  - "jap_review"      → jap_agent (stall detection + coaching nudges)
  - "eod_report"      → eod_agent (bucket apply + Slack report)
  - "resources_check" → resources_agent (HTTP health-check)
  - "call_notes"      → engagement_agent(trigger="call_recap") (REST-triggered)
  - "all"             → full daily run sequence (used for manual/test runs)
"""

from __future__ import annotations

import logging
from typing import Any

from skool_manager.config import GroupConfig

logger = logging.getLogger(__name__)


async def dispatch(config: GroupConfig, trigger: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """Dispatch a trigger to the appropriate agent(s).

    Args:
        config: Group configuration
        trigger: The trigger name (see module docstring)
        payload: Optional payload dict (e.g. call_notes text for call_notes trigger)

    Returns:
        Result dict with status and agent-specific data
    """
    logger.info("hermes: dispatching trigger='%s'", trigger)
    payload = payload or {}

    try:
        if trigger == "scrape":
            return await _run_scrape(config)

        elif trigger == "morning":
            return await _run_morning(config)

        elif trigger == "afternoon":
            return await _run_afternoon(config)

        elif trigger == "jap_review":
            return await _run_jap(config)

        elif trigger == "eod_report":
            return await _run_eod(config)

        elif trigger == "resources_check":
            return await _run_resources(config)

        elif trigger == "call_notes":
            return await _run_call_recap(config, payload)

        elif trigger == "all":
            return await _run_full_sequence(config)

        else:
            logger.warning("hermes: unknown trigger '%s'", trigger)
            return {"status": "failed", "error": f"Unknown trigger: {trigger}"}

    except Exception as e:
        logger.exception("hermes: dispatch failed for trigger='%s': %s", trigger, e)
        return {"status": "failed", "error": str(e), "trigger": trigger}


# ---------------------------------------------------------------------------
# Individual run functions
# ---------------------------------------------------------------------------


async def _run_scrape(config: GroupConfig) -> dict[str, Any]:
    """Run scrape agent."""
    from skool_manager.agents.scrape_agent import run as scrape_run
    return await scrape_run(config)


async def _run_morning(config: GroupConfig) -> dict[str, Any]:
    """Run morning burst: content + engagement + recruiting concurrently."""
    import asyncio
    from skool_manager.agents.content_agent import run as content_run
    from skool_manager.agents.engagement_agent import run as engagement_run
    from skool_manager.agents.recruiting_agent import run as recruiting_run

    logger.info("hermes: morning burst — content + engagement + recruiting")

    # Run concurrently — browser actions are serialized by run_playbook_exclusive lock
    content_result, engagement_result, recruiting_result = await asyncio.gather(
        content_run(config, trigger="morning"),
        engagement_run(config, trigger="scheduled"),
        recruiting_run(config),
        return_exceptions=True,
    )

    # Normalize exceptions
    def _normalize(result: Any, name: str) -> dict[str, Any]:
        if isinstance(result, Exception):
            logger.error("hermes: %s raised during morning burst: %s", name, result)
            return {"status": "failed", "error": str(result)}
        return result

    return {
        "status": "success",
        "trigger": "morning",
        "content": _normalize(content_result, "content_agent"),
        "engagement": _normalize(engagement_result, "engagement_agent"),
        "recruiting": _normalize(recruiting_result, "recruiting_agent"),
    }


async def _run_afternoon(config: GroupConfig) -> dict[str, Any]:
    """Run afternoon post drop."""
    from skool_manager.agents.content_agent import run as content_run
    result = await content_run(config, trigger="afternoon")
    return {"status": result.get("status", "unknown"), "trigger": "afternoon", "content": result}


async def _run_jap(config: GroupConfig) -> dict[str, Any]:
    """Run JAP stall detection + coaching."""
    from skool_manager.agents.jap_agent import run as jap_run
    return await jap_run(config)


async def _run_eod(config: GroupConfig) -> dict[str, Any]:
    """Run EOD bucket-apply + Slack report."""
    from skool_manager.agents.eod_agent import run as eod_run
    return await eod_run(config)


async def _run_resources(config: GroupConfig) -> dict[str, Any]:
    """Run resource link health-check."""
    from skool_manager.agents.resources_agent import run as resources_run
    return await resources_run(config)


async def _run_call_recap(config: GroupConfig, payload: dict[str, Any]) -> dict[str, Any]:
    """Handle /call-notes POST — write notes then trigger engagement agent."""
    from skool_manager.agents.engagement_agent import run as engagement_run
    from skool_manager.vault.writer import write_call_notes
    from datetime import date

    today = date.today().isoformat()

    # Write call notes to vault
    notes_text = payload.get("text", "")
    if notes_text:
        notes_content = (
            f"# Call Notes — {today}\n"
            f"trigger: call-recap\n\n"
            f"{notes_text}"
        )
        write_call_notes(notes_content, run_date=today)
        logger.info("hermes: call notes written for %s", today)

    # Run engagement agent in call_recap mode
    result = await engagement_run(config, trigger="call_recap")
    return {"status": result.get("status", "unknown"), "trigger": "call_notes", "engagement": result}


async def _run_full_sequence(config: GroupConfig) -> dict[str, Any]:
    """Run full daily sequence in order — for manual/test runs only.

    In production, each job is scheduled independently. This chains them
    sequentially for testing or one-shot manual runs.
    """
    results: dict[str, Any] = {"trigger": "all", "status": "success"}

    # 1. Scrape (07:45)
    logger.info("hermes: full sequence — step 1/6 scrape")
    results["scrape"] = await _run_scrape(config)

    # 2. Morning burst (08:00)
    logger.info("hermes: full sequence — step 2/6 morning")
    results["morning"] = await _run_morning(config)

    # 3. Afternoon 1 (14:00)
    logger.info("hermes: full sequence — step 3/6 afternoon_1")
    results["afternoon_1"] = await _run_afternoon(config)

    # 4. Afternoon 2 (16:00)
    logger.info("hermes: full sequence — step 4/6 afternoon_2")
    results["afternoon_2"] = await _run_afternoon(config)

    # 5. JAP review (17:00)
    logger.info("hermes: full sequence — step 5/6 jap")
    results["jap"] = await _run_jap(config)

    # 6. EOD (18:00)
    logger.info("hermes: full sequence — step 6/6 eod")
    results["eod"] = await _run_eod(config)

    # Check for any failures
    failed = [k for k, v in results.items()
              if isinstance(v, dict) and v.get("status") == "failed"]
    if failed:
        results["status"] = "partial"
        results["failed_agents"] = failed

    return results
