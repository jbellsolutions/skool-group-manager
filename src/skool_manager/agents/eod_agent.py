"""
agents/eod_agent.py — EOD report, atomic bucket-update apply, drip advancement.

Schedule: 18:00 daily (config.schedule.cron.eod_report)
Data flow:
  1. Load bucket-updates.md staging entries (written by engagement/recruiting/jap agents)
  2. Apply updates atomically to members.md
     - Gap #17: only increment drip_day if username in dm-sent.txt (DM confirmed sent)
  3. Advance drip_day for INDOCTRINATING members whose DM was sent
  4. Mark INDOCTRINATING→ACTIVE for members who completed the drip sequence
  5. Build EOD Slack report from today's run data
  6. Post Slack report via slack_client
  7. Write eod-agent.md run summary

Atomic write guarantee:
  eod-agent is the LAST agent to write members.md. No other agent writes members.md directly.
  All staging goes through bucket-updates.md, applied here in a single atomic write.
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any

from skool_manager.config import GroupConfig

logger = logging.getLogger(__name__)


async def run(config: GroupConfig) -> dict[str, Any]:
    """Run EOD agent: apply bucket updates, advance drip, send Slack report."""
    today = date.today().isoformat()
    logger.info("eod_agent starting — %s", today)

    results = {
        "status": "success",
        "updates_applied": 0,
        "drip_advances": 0,
        "drip_graduations": 0,
        "slack_posted": False,
        "error": None,
    }

    try:
        # 1. Load staging entries
        from skool_manager.vault.reader import read_bucket_updates, read_dm_sent

        updates = read_bucket_updates(today)
        dm_sent_today = read_dm_sent(today)

        logger.info("eod_agent: %d staged updates, %d DMs confirmed sent today",
                    len(updates), len(dm_sent_today))

        # 2-3. Apply updates + drip logic
        apply_results = await _apply_bucket_updates(
            config=config,
            updates=updates,
            today=today,
            dm_sent_today=dm_sent_today,
        )
        results["updates_applied"] = apply_results["applied"]
        results["drip_advances"] = apply_results["drip_advances"]
        results["drip_graduations"] = apply_results["drip_graduations"]

        # 4. Build and post Slack report
        report = await _build_eod_report(config, today, results)
        slack_ok = await _post_slack_report(config, report)
        results["slack_posted"] = slack_ok

        # 5. Write run summary
        _write_eod_summary(today, results, report)

        logger.info(
            "eod_agent complete: updates=%d drip_advances=%d graduations=%d slack=%s",
            results["updates_applied"], results["drip_advances"],
            results["drip_graduations"], results["slack_posted"],
        )
        return results

    except Exception as e:
        logger.exception("eod_agent failed: %s", e)
        results["status"] = "failed"
        results["error"] = str(e)
        return results


async def _apply_bucket_updates(
    config: GroupConfig,
    updates: list[dict[str, Any]],
    today: str,
    dm_sent_today: set[str],
) -> dict[str, Any]:
    """Apply all staged bucket updates to members.md atomically.

    Also handles drip_day advancement and INDOCTRINATING→ACTIVE graduation.
    Returns counts of applied updates and drip changes.
    """
    from skool_manager.vault.reader import load_members_db
    from skool_manager.vault.writer import write_members_db
    from skool_manager.models import Member, MemberStage

    members = load_members_db(config.vault.member_log_path)
    member_map: dict[str, Any] = {m.username: m.to_dict() for m in members}

    applied = 0
    errors = 0

    # Apply all staged updates
    for update in updates:
        username = update.get("username", "")
        action = update.get("action", "")

        if not username or not action:
            continue

        # PROSPECT upsert — member may not exist in DB yet
        if action == "upsert_prospect":
            if username not in member_map:
                member_map[username] = _new_prospect_record(update.get("data", {}), today)
                applied += 1
            else:
                # Update existing record with any new prospect data
                data = update.get("data", {})
                for k, v in data.items():
                    if k not in ("username",) and v is not None:
                        member_map[username][k] = v
                applied += 1
            continue

        if username not in member_map:
            logger.warning("eod_agent: update for unknown username %s — skipping", username)
            continue

        try:
            if action == "set_field":
                field = update.get("field", "")
                value = update.get("value")
                if field:
                    # Gap #17: drip_day increment requires DM confirmed sent
                    if field == "drip_day":
                        # This shouldn't arrive as set_field — drip_day uses "increment"
                        # but handle it safely anyway
                        if username in dm_sent_today:
                            member_map[username][field] = value
                            applied += 1
                    else:
                        member_map[username][field] = value
                        applied += 1

            elif action == "set_stage":
                value = update.get("value", "")
                if value:
                    member_map[username]["stage"] = value
                    applied += 1

            elif action == "increment":
                field = update.get("field", "")
                if field == "drip_day":
                    # Gap #17: ONLY increment if DM was confirmed sent today
                    if username in dm_sent_today:
                        current = member_map[username].get("drip_day") or 0
                        member_map[username]["drip_day"] = current + 1
                        applied += 1
                    else:
                        logger.debug(
                            "eod_agent: skipping drip_day increment for %s — DM not in dm-sent.txt",
                            username,
                        )
                elif field:
                    current = member_map[username].get(field) or 0
                    member_map[username][field] = current + 1
                    applied += 1

            elif action == "append_bucket":
                bucket = update.get("bucket", "")
                if bucket:
                    buckets = member_map[username].get("buckets") or []
                    if bucket not in buckets:
                        buckets.append(bucket)
                    member_map[username]["buckets"] = buckets
                    applied += 1

            elif action == "remove_bucket":
                bucket = update.get("bucket", "")
                if bucket:
                    buckets = member_map[username].get("buckets") or []
                    member_map[username]["buckets"] = [b for b in buckets if b != bucket]
                    applied += 1

            else:
                logger.warning("eod_agent: unknown action '%s' for %s", action, username)

        except Exception as e:
            logger.error("eod_agent: failed to apply update for %s: %s", username, e)
            errors += 1

    # Drip advancement pass — advance INDOCTRINATING members whose DM was sent today
    drip_advances = 0
    drip_graduations = 0

    for username, m in member_map.items():
        if m.get("stage") != MemberStage.INDOCTRINATING.value:
            continue
        if username not in dm_sent_today:
            continue

        current_drip = m.get("drip_day") or 0
        max_drip = config.engagement.drip_sequence_days

        # Advance drip day (only if not already incremented by explicit "increment" update above)
        # Check: was there an explicit drip increment update for this user?
        has_explicit_increment = any(
            u.get("username") == username and u.get("action") == "increment"
            and u.get("field") == "drip_day"
            for u in updates
        )
        if not has_explicit_increment:
            # Auto-advance: member is INDOCTRINATING, DM was sent today
            new_drip = current_drip + 1
            m["drip_day"] = new_drip
            drip_advances += 1
            logger.debug("eod_agent: drip advance for %s: day %d → %d", username, current_drip, new_drip)

            # Check graduation
            if new_drip >= max_drip:
                m["stage"] = MemberStage.ACTIVE.value
                drip_graduations += 1
                logger.info(
                    "eod_agent: %s graduated from drip sequence (day %d >= %d)",
                    username, new_drip, max_drip,
                )
        else:
            # Explicit increment already applied — just check graduation
            current_after = m.get("drip_day") or 0
            if current_after >= max_drip and m.get("stage") == MemberStage.INDOCTRINATING.value:
                m["stage"] = MemberStage.ACTIVE.value
                drip_graduations += 1

    # RE_ENGAGED transition: STALLED members with recent activity become RE_ENGAGED
    re_engaged = _apply_re_engage_transitions(member_map, today, config)
    if re_engaged:
        applied += re_engaged

    # Atomic write
    updated_members = [Member.from_dict(m) for m in member_map.values()]
    write_members_db(updated_members, config.vault.member_log_path)

    if errors:
        logger.warning("eod_agent: %d update errors (see logs above)", errors)

    return {
        "applied": applied,
        "drip_advances": drip_advances,
        "drip_graduations": drip_graduations,
    }


def _apply_re_engage_transitions(
    member_map: dict[str, Any],
    today: str,
    config: GroupConfig,
) -> int:
    """Detect STALLED members who re-engaged (recent activity) and set stage=RE_ENGAGED."""
    from skool_manager.models import MemberStage

    count = 0
    today_date = date.fromisoformat(today)
    re_engage_window_days = 7  # activity within last 7 days = re-engaged

    for username, m in member_map.items():
        if m.get("stage") != MemberStage.STALLED.value:
            continue

        last_activity = m.get("last_activity_date")
        if not last_activity:
            continue

        try:
            activity_date = date.fromisoformat(str(last_activity))
            days_since = (today_date - activity_date).days
            if days_since <= re_engage_window_days:
                m["stage"] = MemberStage.RE_ENGAGED.value
                m["re_engaged_since"] = today
                logger.info("eod_agent: %s re-engaged (activity %d days ago)", username, days_since)
                count += 1
        except (ValueError, AttributeError):
            pass

    return count


def _new_prospect_record(data: dict[str, Any], today: str) -> dict[str, Any]:
    """Create a new PROSPECT member record from Exa discovery data."""
    from skool_manager.models import MemberStage

    return {
        "username": data.get("username", ""),
        "display_name": data.get("display_name", data.get("username", "")),
        "profile_url": data.get("profile_url", ""),
        "skool_join_date": None,
        "first_seen_date": today,
        "stage": MemberStage.PROSPECT.value,
        "buckets": [],
        "drip_day": 0,
        "drip_started_at": None,
        "stalled_since": None,
        "re_engaged_since": None,
        "last_activity_date": None,
        "last_dm_sent_date": None,
        "welcome_dm_sent_at": None,
        "intake_call_attended": False,
        "custom_kpis": {},
        "notes": f"Discovered via {data.get('source', 'unknown')} on {today}",
    }


async def _build_eod_report(
    config: GroupConfig,
    today: str,
    results: dict[str, Any],
) -> str:
    """Build the EOD Slack report from today's run data."""
    from skool_manager.vault.reader import (
        load_members_db,
        read_dm_sent,
        read_run_file,
    )
    from skool_manager.tools.dm_counter import get_dm_count_today
    from skool_manager.models import MemberStage

    members = load_members_db(config.vault.member_log_path)
    dm_sent_today = read_dm_sent(today)
    dm_count = await get_dm_count_today(today)

    # Stage breakdown
    stage_counts: dict[str, int] = {}
    for m in members:
        stage = m.stage or "unknown"
        stage_counts[stage] = stage_counts.get(stage, 0) + 1

    new_members_count = stage_counts.get(MemberStage.NEW_MEMBER.value, 0)
    indoc_count = stage_counts.get(MemberStage.INDOCTRINATING.value, 0)
    active_count = stage_counts.get(MemberStage.ACTIVE.value, 0)
    stalled_count = stage_counts.get(MemberStage.STALLED.value, 0)

    # Scrape agent results
    scrape_report = read_run_file("scrape-agent", today)
    new_members_today = _extract_count_from_report(scrape_report, "new_members_count") or 0
    churned_today = _extract_count_from_report(scrape_report, "churned_count") or 0
    total_members = len(members)

    # JAP report
    jap_report = read_run_file("jap-agent", today)
    newly_stalled = _extract_count_from_report(jap_report, "newly_stalled") or 0

    format_style = getattr(config.notifications, "eod_format", "summary")

    if format_style == "xander-checklist":
        report = _format_xander_checklist(
            today=today,
            config=config,
            total_members=total_members,
            new_members_today=new_members_today,
            churned_today=churned_today,
            dm_count=dm_count,
            active_count=active_count,
            indoc_count=indoc_count,
            stalled_count=stalled_count,
            newly_stalled=newly_stalled,
            drip_advances=results["drip_advances"],
            drip_graduations=results["drip_graduations"],
        )
    elif format_style == "table":
        report = _format_table(
            today=today,
            total_members=total_members,
            stage_counts=stage_counts,
            dm_count=dm_count,
            new_members_today=new_members_today,
        )
    else:
        report = _format_summary(
            today=today,
            config=config,
            total_members=total_members,
            new_members_today=new_members_today,
            dm_count=dm_count,
            stalled_count=stalled_count,
        )

    return report


def _format_xander_checklist(
    today: str, config: GroupConfig, total_members: int,
    new_members_today: int, churned_today: int, dm_count: int,
    active_count: int, indoc_count: int, stalled_count: int,
    newly_stalled: int, drip_advances: int, drip_graduations: int,
) -> str:
    """Format EOD report as Xander-style checklist for Slack."""
    daily_cap = config.recruiting.daily_outreach_target
    pct = int((dm_count / daily_cap * 100)) if daily_cap else 0

    lines = [
        f"*EOD Report — {today}* | {config.group.name}",
        "",
        f"*Members* ({total_members} total)",
        f"  ✅ New today: {new_members_today}",
        f"  📉 Churned: {churned_today}" if churned_today else "  ✅ No churn today",
        f"  🎓 Drip graduations: {drip_graduations}" if drip_graduations else "  — No drip graduations",
        "",
        f"*DMs* ({dm_count}/{daily_cap} = {pct}% of cap)",
        f"  📨 Sent today: {dm_count}",
        f"  🔄 Drip advances: {drip_advances}",
        "",
        f"*Health*",
        f"  🟢 Active: {active_count}",
        f"  📚 Indoctrinating: {indoc_count}",
        f"  🔴 Stalled: {stalled_count}" + (f" (+{newly_stalled} new)" if newly_stalled else ""),
    ]

    return "\n".join(lines)


def _format_table(
    today: str, total_members: int, stage_counts: dict[str, int],
    dm_count: int, new_members_today: int,
) -> str:
    """Format EOD report as a Slack-friendly table."""
    rows = "\n".join(
        f"  {stage}: {count}"
        for stage, count in sorted(stage_counts.items())
    )
    return (
        f"EOD Report — {today}\n"
        f"Total members: {total_members}\n"
        f"New today: {new_members_today}\n"
        f"DMs sent: {dm_count}\n"
        f"Stage breakdown:\n{rows}"
    )


def _format_summary(
    today: str, config: GroupConfig, total_members: int,
    new_members_today: int, dm_count: int, stalled_count: int,
) -> str:
    """Format EOD report as a brief summary."""
    return (
        f"{config.group.name} EOD — {today}\n"
        f"Members: {total_members} total, {new_members_today} new\n"
        f"DMs sent: {dm_count} | Stalled: {stalled_count}"
    )


def _extract_count_from_report(report_text: str, field: str) -> int | None:
    """Extract a numeric count from a run report file."""
    import re
    if not report_text:
        return None
    match = re.search(rf"{re.escape(field)}:\s*(\d+)", report_text)
    if match:
        return int(match.group(1))
    return None


async def _post_slack_report(config: GroupConfig, report: str) -> bool:
    """Post EOD report to Slack webhook."""
    from skool_manager.tools.slack_client import post_message

    webhook_url = config.operator.slack_webhook_url
    if not webhook_url:
        logger.warning("eod_agent: no Slack webhook URL configured — skipping report")
        return False

    try:
        await post_message(webhook_url=webhook_url, text=report)
        logger.info("eod_agent: Slack report posted")
        return True
    except Exception as e:
        logger.error("eod_agent: Slack post failed — %s", e)
        return False


def _write_eod_summary(today: str, results: dict[str, Any], report: str) -> None:
    """Write eod-agent run summary to vault."""
    from skool_manager.vault.writer import write_run_file

    content = f"""# EOD Agent — {today}
# Writer: eod-agent

summary:
  status: {results["status"]}
  updates_applied: {results["updates_applied"]}
  drip_advances: {results["drip_advances"]}
  drip_graduations: {results["drip_graduations"]}
  slack_posted: {results["slack_posted"]}
  error: {results.get("error") or "null"}

slack_report:
{chr(10).join("  " + line for line in report.splitlines())}
"""

    write_run_file("eod-agent", content, run_date=today)
    logger.debug("eod-agent summary written for %s", today)
