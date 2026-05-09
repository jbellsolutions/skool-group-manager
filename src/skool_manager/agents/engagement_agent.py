"""
agents/engagement_agent.py — Welcome DMs, drip DMs, call-recap DMs, and comments.

Schedule: 08:00 daily (morning burst) + triggered by /call-notes POST
Data flow:
  1. Build DM budget (T1-T4: welcome, intake reminders, call-recap, drip)
  2. For each candidate, generate personalized message via LLM
  3. Send via send-dm playbook
  4. Write bucket-updates.md staging entries
  5. Optionally: comment on top recent posts (feature: comment_engagement)
"""

from __future__ import annotations

import logging
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any

from skool_manager.config import GroupConfig

logger = logging.getLogger(__name__)

# Tier types this agent handles (T1-T4 only — T5+ are recruiting/JAP)
ENGAGEMENT_TIERS = {"welcome", "intake_reminder", "call_recap", "drip"}


async def run(config: GroupConfig, trigger: str = "scheduled") -> dict[str, Any]:
    """Run engagement agent: welcome DMs, drip, call-recap, comments.

    Args:
        config: Group configuration
        trigger: "scheduled" | "call_recap" — changes which tiers are prioritized
    """
    today = date.today().isoformat()
    logger.info("engagement_agent starting — %s (trigger=%s)", today, trigger)

    results = {
        "status": "success",
        "dms_sent": 0,
        "dms_failed": 0,
        "comments_posted": 0,
        "bucket_updates": [],
        "error": None,
    }

    try:
        from skool_manager.orchestrator.dm_budget import build_dm_budget

        budget = await build_dm_budget(config, today)
        # Filter to engagement tiers only
        my_candidates = [c for c in budget.candidates if c.dm_type in ENGAGEMENT_TIERS]

        logger.info("engagement_agent: %d candidates in tiers 1-4", len(my_candidates))

        for candidate in my_candidates:
            dm_result = await _send_dm_for_candidate(config, candidate, today)
            if dm_result["status"] == "success":
                results["dms_sent"] += 1
                results["bucket_updates"].extend(
                    _build_bucket_updates(candidate, today, dm_result)
                )
            elif dm_result["status"] == "skipped":
                pass  # Cap reached or already sent
            else:
                results["dms_failed"] += 1
                logger.warning(
                    "DM failed for %s: %s", candidate.username, dm_result.get("error")
                )

            # Stop if cap reached
            if dm_result.get("status") == "skipped" and "cap" in (dm_result.get("error") or ""):
                logger.info("DM cap reached — stopping engagement loop")
                break

        # Write bucket updates
        if results["bucket_updates"]:
            await _write_bucket_updates(config, today, results["bucket_updates"])

        # Comment engagement (feature-flagged)
        if config.features.comment_engagement:
            comments = await _run_comment_engagement(config, today)
            results["comments_posted"] = comments

        logger.info(
            "engagement_agent complete: sent=%d failed=%d comments=%d",
            results["dms_sent"], results["dms_failed"], results["comments_posted"],
        )
        return results

    except Exception as e:
        logger.exception("engagement_agent failed: %s", e)
        results["status"] = "failed"
        results["error"] = str(e)
        return results


async def _send_dm_for_candidate(
    config: GroupConfig,
    candidate: Any,
    today: str,
) -> dict[str, Any]:
    """Generate and send a DM for a single candidate."""
    from skool_manager.browser.session import run_playbook_exclusive

    # Generate message text via LLM
    message_text = await _generate_dm_text(config, candidate)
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


async def _generate_dm_text(config: GroupConfig, candidate: Any) -> str:
    """Generate personalized DM text using LLM."""
    from skool_manager.tools.model_client import complete_with_system

    member = candidate.context.get("member", {})
    display_name = candidate.display_name or candidate.username

    system = (
        f"You are {config.operator.brand_name}, operator of {config.group.name}. "
        f"Voice: {config.content.tone}. "
        "Write a direct, personal Skool DM (100-200 words). No subject line. "
        "Start with their first name. Sign as " + config.operator.brand_name + "."
    )

    if candidate.dm_type == "welcome":
        prompt = (
            f"Write a welcome DM for {display_name}, who just joined {config.group.name}.\n"
            "Key points: warm welcome, what the group is about, invite to the next intake call, "
            f"call time: {config.engagement.intake_call_time} ({config.engagement.intake_call_platform})."
        )
    elif candidate.dm_type == "intake_reminder":
        prompt = (
            f"Write an intake call reminder DM for {display_name}.\n"
            f"They joined but haven't attended yet. "
            f"Call schedule: {config.engagement.intake_call_time} ({config.engagement.intake_call_platform}). "
            "Keep it short and inviting — not pushy."
        )
    elif candidate.dm_type == "call_recap":
        call_notes = candidate.context.get("call_notes", "")
        prompt = (
            f"Write a post-call recap DM for {display_name} who attended today's call.\n"
            f"Call notes summary: {call_notes[:500]}\n"
            "Reference something specific from the call. Encourage next steps."
        )
    elif candidate.dm_type == "drip":
        drip_day = candidate.context.get("drip_day", 1)
        # Load template if it exists
        template_text = _load_drip_template(config, drip_day)
        if template_text:
            # Personalize by substituting name
            return template_text.replace("{{name}}", display_name).replace(
                "{{first_name}}", display_name.split()[0]
            )
        prompt = (
            f"Write day-{drip_day} indoctrination DM for {display_name}.\n"
            f"Day {drip_day} of {config.engagement.drip_sequence_days}. "
            "Focus on building habit, encouraging group participation, sharing a quick tip."
        )
    else:
        prompt = f"Write a check-in DM for {display_name} in {config.group.name}."

    try:
        return await complete_with_system(system=system, prompt=prompt, max_tokens=300)
    except Exception as e:
        logger.error("LLM DM generation failed for %s: %s", candidate.username, e)
        return ""


def _load_drip_template(config: GroupConfig, drip_day: int) -> str:
    """Load a drip template file if it exists."""
    template_path = Path(config.engagement.drip_templates_path) / f"day-{drip_day}.md"
    if template_path.exists():
        return template_path.read_text().strip()
    return ""


def _build_bucket_updates(
    candidate: Any, today: str, dm_result: dict
) -> list[dict[str, Any]]:
    """Build staging bucket-updates for a successfully sent DM."""
    updates = []
    now_iso = datetime.utcnow().isoformat() + "Z"
    member = candidate.context.get("member", {})

    updates.append({
        "username": candidate.username,
        "action": "set_field",
        "field": "last_dm_sent_date",
        "value": today,
        "agent": "engagement-agent",
    })

    if candidate.dm_type == "welcome":
        updates.append({
            "username": candidate.username,
            "action": "set_stage",
            "value": "INDOCTRINATING",
            "agent": "engagement-agent",
            "reason": "welcome_dm_sent",
        })
        updates.append({
            "username": candidate.username,
            "action": "set_field",
            "field": "welcome_dm_sent_at",
            "value": now_iso,
            "agent": "engagement-agent",
        })
        updates.append({
            "username": candidate.username,
            "action": "set_field",
            "field": "drip_day",
            "value": 1,
            "agent": "engagement-agent",
        })
        updates.append({
            "username": candidate.username,
            "action": "set_field",
            "field": "drip_started_at",
            "value": today,
            "agent": "engagement-agent",
        })

    return updates


async def _write_bucket_updates(
    config: GroupConfig, today: str, updates: list[dict]
) -> None:
    """Append bucket updates to today's staging file."""
    from skool_manager.vault.writer import write_bucket_updates
    write_bucket_updates(updates, today)
    logger.debug("Wrote %d bucket updates", len(updates))


async def _run_comment_engagement(config: GroupConfig, today: str) -> int:
    """Comment on top recent posts in the group feed. Returns count posted."""
    from skool_manager.vault.reader import load_members_db
    from skool_manager.browser.session import run_playbook_exclusive
    from skool_manager.tools.model_client import complete_with_system

    # For comment engagement we'd normally discover posts to comment on
    # via a scrape pass. Since the scrape agent already ran, we look for
    # any posts noted in member-activity that deserve a comment.
    # For V1, this is a light-touch feature — comment on at most 3 posts.
    logger.debug("comment_engagement: feature enabled but post discovery limited in V1")
    return 0  # V1 placeholder — full implementation needs feed post discovery
