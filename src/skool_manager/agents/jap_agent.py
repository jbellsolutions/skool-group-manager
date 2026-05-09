"""
agents/jap_agent.py — JAP (Job Attainment Program) stall detection and coaching.

Schedule: 17:00 daily (config.schedule.cron.jap_review)
Data flow:
  1. Load members DB → detect STALLED transitions
  2. Build DM budget (T5-T6: JAP nudges, re-engagement DMs)
  3. Generate coaching nudge messages via LLM
  4. Send via send-dm playbook
  5. Write bucket-updates.md staging entries (stage changes, stall markers)
  6. Write jap-agent.md run report

JAP Tier definitions:
  T5: JAP coaching nudges — newly STALLED members (stalled_since within 3 days)
  T6: Re-engagement DMs — STALLED members past re_engage_threshold_days
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any

from skool_manager.config import GroupConfig

logger = logging.getLogger(__name__)

JAP_TIERS = {"jap_nudge", "re_engagement"}


async def run(config: GroupConfig) -> dict[str, Any]:
    """Run JAP agent: stall detection, coaching nudges, re-engagement DMs."""
    today = date.today().isoformat()
    logger.info("jap_agent starting — %s", today)

    results = {
        "status": "success",
        "newly_stalled": 0,
        "dms_sent": 0,
        "dms_failed": 0,
        "bucket_updates": [],
        "error": None,
    }

    try:
        from skool_manager.vault.reader import load_members_db
        from skool_manager.models import MemberStage

        members = load_members_db(config.vault.member_log_path)

        # 1. Detect stall transitions — members whose last_activity_date crossed the threshold
        stall_updates = _detect_stall_transitions(members, today, config)
        results["newly_stalled"] = len(stall_updates)
        results["bucket_updates"].extend(stall_updates)

        logger.info("jap_agent: %d new stall transitions detected", results["newly_stalled"])

        # 2. Build DM budget — T5 and T6 candidates
        from skool_manager.orchestrator.dm_budget import build_dm_budget

        budget = await build_dm_budget(config, today)
        my_candidates = [c for c in budget.candidates if c.dm_type in JAP_TIERS]

        logger.info("jap_agent: %d coaching/re-engagement candidates", len(my_candidates))

        # 3-4. Generate and send DMs
        for candidate in my_candidates:
            dm_result = await _send_coaching_dm(config, candidate, today)
            if dm_result["status"] == "success":
                results["dms_sent"] += 1
                results["bucket_updates"].append({
                    "username": candidate.username,
                    "action": "set_field",
                    "field": "last_dm_sent_date",
                    "value": today,
                    "agent": "jap-agent",
                })
            elif dm_result["status"] == "skipped":
                break  # DM cap reached
            else:
                results["dms_failed"] += 1
                logger.warning(
                    "jap_agent: DM failed for %s — %s",
                    candidate.username, dm_result.get("error"),
                )

        # 5. Write bucket updates
        if results["bucket_updates"]:
            from skool_manager.vault.writer import write_bucket_updates
            write_bucket_updates(results["bucket_updates"], run_date=today)

        # 6. Write run report
        await _write_jap_report(config, today, results, members)

        logger.info(
            "jap_agent complete: stalled=%d sent=%d failed=%d",
            results["newly_stalled"], results["dms_sent"], results["dms_failed"],
        )
        return results

    except Exception as e:
        logger.exception("jap_agent failed: %s", e)
        results["status"] = "failed"
        results["error"] = str(e)
        return results


def _detect_stall_transitions(
    members: list[Any],
    today: str,
    config: GroupConfig,
) -> list[dict[str, Any]]:
    """Detect members who have newly crossed the stall threshold.

    A member is newly stalled when:
      - stage is ACTIVE or INDOCTRINATING (not already STALLED/CHURNED/GRADUATED)
      - last_activity_date is set
      - today - last_activity_date > stall_threshold_days
      - stalled_since is not already set (hasn't been marked stalled before)

    Returns list of bucket-update dicts (set_stage + set_field stalled_since).
    """
    from skool_manager.models import MemberStage

    updates = []
    stall_threshold = config.jap.stall_threshold_days
    today_date = date.fromisoformat(today)

    active_stages = {MemberStage.ACTIVE.value, MemberStage.INDOCTRINATING.value}

    for m in members:
        # Only check active/indoctrinating members without an existing stall marker
        if m.stage not in active_stages:
            continue
        if m.stalled_since:
            continue  # already stalled, don't re-mark

        last_activity = m.last_activity_date
        if not last_activity:
            continue

        try:
            activity_date = date.fromisoformat(str(last_activity))
            days_inactive = (today_date - activity_date).days
            if days_inactive < stall_threshold:
                continue
        except (ValueError, AttributeError):
            continue

        logger.info(
            "jap_agent: %s stalled — %d days since last activity (threshold: %d)",
            m.username, days_inactive, stall_threshold,
        )

        updates.append({
            "username": m.username,
            "action": "set_stage",
            "value": MemberStage.STALLED.value,
            "agent": "jap-agent",
            "reason": f"inactive_{days_inactive}_days",
        })
        updates.append({
            "username": m.username,
            "action": "set_field",
            "field": "stalled_since",
            "value": today,
            "agent": "jap-agent",
        })

    return updates


async def _send_coaching_dm(
    config: GroupConfig,
    candidate: Any,
    today: str,
) -> dict[str, Any]:
    """Generate and send a JAP coaching or re-engagement DM."""
    from skool_manager.browser.session import run_playbook_exclusive

    message_text = await _generate_coaching_text(config, candidate)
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


async def _generate_coaching_text(config: GroupConfig, candidate: Any) -> str:
    """Generate personalized JAP coaching or re-engagement message via LLM."""
    from skool_manager.tools.model_client import complete_with_system

    display_name = candidate.display_name or candidate.username
    member = candidate.context.get("member", {})

    system = (
        f"You are {config.operator.brand_name}, operator of {config.group.name}. "
        f"Voice: {config.content.tone}. "
        "Write a short, empathetic, direct DM (80-150 words). "
        "No guilt-tripping. Supportive coach energy. "
        "Sign as " + config.operator.brand_name + "."
    )

    stalled_days = candidate.context.get("stalled_days", "a few")

    if candidate.dm_type == "jap_nudge":
        # Get member's KPI context if available
        kpi_context = _format_kpi_context(member, config)
        prompt = (
            f"Write a coaching nudge DM for {display_name}.\n"
            f"They've been quiet in {config.group.name} for a couple days. "
            "Check in warmly. Ask how things are going with their goals. "
            f"{kpi_context}"
            "One specific question to re-engage them. Keep it short."
        )
    elif candidate.dm_type == "re_engagement":
        prompt = (
            f"Write a re-engagement DM for {display_name}.\n"
            f"They've been inactive in {config.group.name} for about {stalled_days} days. "
            "Acknowledge the gap without judgment. "
            "Remind them of one specific thing they can do RIGHT NOW in the group. "
            "Give them an easy on-ramp back. Under 150 words."
        )
    else:
        prompt = (
            f"Write a check-in DM for {display_name} who hasn't been active in {config.group.name}."
        )

    try:
        return await complete_with_system(system=system, prompt=prompt, max_tokens=250)
    except Exception as e:
        logger.error("LLM JAP coaching generation failed for %s: %s", candidate.username, e)
        return ""


def _format_kpi_context(member: dict[str, Any], config: GroupConfig) -> str:
    """Format member's KPI progress for the coaching prompt."""
    kpis = member.get("custom_kpis", {}) or {}
    if not kpis or not config.jap.kpi_fields:
        return ""

    lines = []
    for field in config.jap.kpi_fields:
        value = kpis.get(field)
        if value is not None:
            # Convert field name to readable label (emails_sent → emails sent)
            label = field.replace("_", " ")
            lines.append(f"{label}: {value}")

    if not lines:
        return ""

    return f"Their KPI progress: {', '.join(lines)}. "


async def _write_jap_report(
    config: GroupConfig,
    today: str,
    results: dict[str, Any],
    members: list[Any],
) -> None:
    """Write jap-agent run report to vault/runs/<today>/jap-agent.md."""
    from skool_manager.vault.writer import write_run_file
    from skool_manager.models import MemberStage

    # Build stall summary
    stalled_members = [m for m in members if m.stage == MemberStage.STALLED.value]
    re_engaged_members = [m for m in members if m.stage == MemberStage.RE_ENGAGED.value]

    stall_lines = [
        f"  - {m.username} (stalled_since: {m.stalled_since or 'unknown'})"
        for m in stalled_members[:20]  # cap at 20 for readability
    ]
    re_engage_lines = [
        f"  - {m.username}"
        for m in re_engaged_members[:10]
    ]

    content = f"""# JAP Agent — {today}
# Writer: jap-agent
# Readers: eod-agent

summary:
  newly_stalled: {results["newly_stalled"]}
  total_stalled: {len(stalled_members)}
  total_re_engaged: {len(re_engaged_members)}
  coaching_dms_sent: {results["dms_sent"]}
  coaching_dms_failed: {results["dms_failed"]}
  status: {results["status"]}

currently_stalled:
{chr(10).join(stall_lines) if stall_lines else "  # none"}

re_engaged_members:
{chr(10).join(re_engage_lines) if re_engage_lines else "  # none"}
"""

    write_run_file("jap-agent", content, run_date=today)
    logger.debug("jap-agent report written for %s", today)
