"""
agents/recruiting_agent.py — Outreach DMs to warm leads and prospects.

Schedule: 08:00 daily (morning burst, concurrent with engagement_agent)
Data flow:
  1. Build DM budget (T7-T9: warm follow-up, connection, cold outreach)
  2. Optionally: discover new prospects via Exa (feature: cold_recruiting)
  3. Generate personalized outreach messages via LLM
  4. Send via send-dm playbook
  5. Write bucket-updates.md staging entries
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any

from skool_manager.config import GroupConfig

logger = logging.getLogger(__name__)

RECRUITING_TIERS = {"warm_followup", "connection", "cold_outreach"}


async def run(config: GroupConfig) -> dict[str, Any]:
    """Run recruiting agent: warm follow-up, connection, cold outreach DMs."""
    today = date.today().isoformat()
    logger.info("recruiting_agent starting — %s", today)

    results = {
        "status": "success",
        "dms_sent": 0,
        "dms_failed": 0,
        "new_prospects_found": 0,
        "bucket_updates": [],
        "error": None,
    }

    try:
        from skool_manager.orchestrator.dm_budget import build_dm_budget

        budget = await build_dm_budget(config, today)
        my_candidates = [c for c in budget.candidates if c.dm_type in RECRUITING_TIERS]

        # Optionally discover new prospects via Exa
        if config.features.cold_recruiting:
            new_prospects = await _discover_prospects(config)
            results["new_prospects_found"] = len(new_prospects)
            # Stage them as PROSPECT in bucket-updates for eod-agent to add
            if new_prospects:
                prospect_updates = [
                    {
                        "username": p.get("username", ""),
                        "action": "upsert_prospect",
                        "data": p,
                        "agent": "recruiting-agent",
                    }
                    for p in new_prospects
                    if p.get("username")
                ]
                results["bucket_updates"].extend(prospect_updates)

        logger.info("recruiting_agent: %d candidates in tiers 7-9", len(my_candidates))

        for candidate in my_candidates:
            dm_result = await _send_outreach_dm(config, candidate, today)
            if dm_result["status"] == "success":
                results["dms_sent"] += 1
                results["bucket_updates"].append({
                    "username": candidate.username,
                    "action": "set_field",
                    "field": "last_dm_sent_date",
                    "value": today,
                    "agent": "recruiting-agent",
                })
            elif dm_result["status"] == "skipped":
                break  # Cap reached
            else:
                results["dms_failed"] += 1

        if results["bucket_updates"]:
            from skool_manager.vault.writer import write_bucket_updates
            write_bucket_updates(results["bucket_updates"], today)

        logger.info(
            "recruiting_agent complete: sent=%d failed=%d prospects=%d",
            results["dms_sent"], results["dms_failed"], results["new_prospects_found"],
        )
        return results

    except Exception as e:
        logger.exception("recruiting_agent failed: %s", e)
        results["status"] = "failed"
        results["error"] = str(e)
        return results


async def _send_outreach_dm(
    config: GroupConfig,
    candidate: Any,
    today: str,
) -> dict[str, Any]:
    """Generate and send a recruiting outreach DM."""
    from skool_manager.browser.session import run_playbook_exclusive

    message_text = await _generate_outreach_text(config, candidate)
    if not message_text:
        return {"status": "failed", "error": "LLM returned empty message"}

    context = {
        "group_url": config.group.skool_url,
        "slack_webhook_url": config.operator.slack_webhook_url,
        "aggressive": False,
        "recipient_username": candidate.username,
        "recipient_profile_url": candidate.profile_url or "",
        "message_text": message_text,
        "daily_outreach_target": config.recruiting.daily_outreach_target,
        "dm_date": today,
    }

    return await run_playbook_exclusive("send-dm", context)


async def _generate_outreach_text(config: GroupConfig, candidate: Any) -> str:
    """Generate personalized outreach message via LLM."""
    from skool_manager.tools.model_client import complete_with_system

    display_name = candidate.display_name or candidate.username

    system = (
        f"You are {config.operator.brand_name}, operator of {config.group.name}. "
        f"Voice: {config.content.tone}. "
        "Write a short, personal outreach DM (80-150 words). "
        "No cold-sales energy. Direct, genuine, valuable. "
        "Sign as " + config.operator.brand_name + "."
    )

    if candidate.dm_type == "warm_followup":
        prompt = (
            f"Write a follow-up DM for {display_name}.\n"
            f"We reached out a few days ago about {config.group.name}. "
            "Brief, friendly, no pressure. Ask if they had questions."
        )
    elif candidate.dm_type == "connection":
        prompt = (
            f"Write an initial connection DM for {display_name}.\n"
            f"Invite them to check out {config.group.name}. "
            "Mention one concrete benefit. Keep it short."
        )
    else:
        prompt = (
            f"Write a cold outreach DM for {display_name}.\n"
            f"Introduce {config.group.name}, mention what members gain. "
            "One clear CTA. Under 120 words."
        )

    try:
        return await complete_with_system(system=system, prompt=prompt, max_tokens=250)
    except Exception as e:
        logger.error("LLM outreach generation failed for %s: %s", candidate.username, e)
        return ""


async def _discover_prospects(config: GroupConfig) -> list[dict[str, Any]]:
    """Discover new prospects via Exa social search."""
    from skool_manager.tools.exa_client import search_social_leads

    query = f"job seeker AI productivity {config.group.name} community"
    try:
        results = await search_social_leads(query=query, num_results=5)
        prospects = []
        for r in results:
            # Extract username from URL if it's a Skool profile
            url = r.get("url", "")
            if "skool.com/@" in url:
                username = url.split("/@")[-1].split("/")[0].lower()
                prospects.append({
                    "username": username,
                    "display_name": r.get("title", username),
                    "profile_url": url,
                    "source": "exa_search",
                })
        return prospects
    except Exception as e:
        logger.error("Exa prospect discovery failed: %s", e)
        return []
