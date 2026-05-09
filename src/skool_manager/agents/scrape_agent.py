"""
agents/scrape_agent.py — Scrape members + activity, merge into database.

Schedule: 07:45 daily (config.schedule.cron.scrape)
Data flow:
  1. Run scrape-members playbook → raw members list + activity feed
  2. Load existing vault/data/<group>-members.md
  3. Call merge_scraped_into_db() → merged DB + new_usernames + churned_usernames
  4. Write updated members.md
  5. Write member-activity.md (today's run summary for other agents)
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any

from skool_manager.config import GroupConfig

logger = logging.getLogger(__name__)


async def run(config: GroupConfig) -> dict[str, Any]:
    """Run the scrape agent.

    Returns:
        status: "success" | "failed"
        members_total: int
        new_members: list[str]
        churned_members: list[str]
        error: str | None
    """
    today = date.today().isoformat()
    logger.info("scrape_agent starting — %s", today)

    try:
        # 1. Run browser playbook
        scrape_result = await _run_scrape_playbook(config)
        if scrape_result["status"] != "success":
            return {
                "status": "failed",
                "error": f"Scrape playbook failed: {scrape_result.get('error')}",
                "members_total": 0,
                "new_members": [],
                "churned_members": [],
            }

        scraped_members: list[dict] = scrape_result.get("members", [])
        activity_feed: list[dict] = scrape_result.get("activity_feed", [])
        logger.info("Playbook returned %d members, %d activity entries", len(scraped_members), len(activity_feed))

        # 2. Load existing DB
        from skool_manager.vault.reader import load_members_db
        existing_db = load_members_db(config.vault.member_log_path)

        # 3. Merge
        from skool_manager.vault.merger import merge_scraped_into_db
        merged_dicts, new_usernames, churned_usernames = merge_scraped_into_db(
            scraped=scraped_members,
            existing_db=existing_db,
            today=today,
            activity_feed=activity_feed,
            drip_sequence_days=config.engagement.drip_sequence_days,
        )

        logger.info(
            "Merge complete: %d total, %d new, %d churned",
            len(merged_dicts), len(new_usernames), len(churned_usernames),
        )

        # 4. Write updated members DB
        from skool_manager.models import Member
        from skool_manager.vault.writer import write_members_db
        merged_members = [Member.from_dict(m) for m in merged_dicts]
        write_members_db(merged_members, config.vault.member_log_path)

        # 5. Write member-activity.md for other agents
        await _write_member_activity(
            config=config,
            today=today,
            new_usernames=new_usernames,
            churned_usernames=churned_usernames,
            total_members=len(merged_members),
            activity_feed=activity_feed,
            merged_members=merged_members,
        )

        logger.info("scrape_agent complete")
        return {
            "status": "success",
            "members_total": len(merged_members),
            "new_members": new_usernames,
            "churned_members": churned_usernames,
            "error": None,
        }

    except Exception as e:
        logger.exception("scrape_agent failed: %s", e)
        return {
            "status": "failed",
            "error": str(e),
            "members_total": 0,
            "new_members": [],
            "churned_members": [],
        }


async def _run_scrape_playbook(config: GroupConfig) -> dict[str, Any]:
    """Execute the browser scrape playbook."""
    from skool_manager.browser.session import run_playbook_exclusive

    context = {
        "group_url": config.group.skool_url,
        "group_slug": config.group.slug,
        "slack_webhook_url": config.operator.slack_webhook_url,
        "aggressive": False,
        "max_scrape_pages": getattr(config.features, "max_scrape_pages", 10),
    }
    return await run_playbook_exclusive("scrape-members", context)


async def _write_member_activity(
    config: GroupConfig,
    today: str,
    new_usernames: list[str],
    churned_usernames: list[str],
    total_members: int,
    activity_feed: list[dict],
    merged_members: list[Any],
) -> None:
    """Write the daily member-activity.md that other agents consume."""
    from skool_manager.vault.writer import write_member_activity

    # Build new member details for engagement-agent
    member_map = {m.username: m for m in merged_members}

    new_member_lines = []
    for username in new_usernames:
        m = member_map.get(username)
        if m:
            new_member_lines.append(
                f"  - username: {username}\n"
                f"    display_name: {m.display_name}\n"
                f"    profile_url: {m.profile_url or ''}\n"
                f"    skool_join_date: {m.skool_join_date or ''}"
            )
        else:
            new_member_lines.append(f"  - username: {username}")

    activity_lines = [
        f"  - username: {a['username']}, last_post_date: {a['last_post_date']}"
        for a in activity_feed[:50]  # cap at 50 entries
    ]

    content = f"""# Member Activity — {today}
# Written by: scrape-agent
# Readers: engagement-agent, jap-agent, eod-agent

summary:
  total_members: {total_members}
  new_members_count: {len(new_usernames)}
  churned_count: {len(churned_usernames)}
  activity_entries: {len(activity_feed)}

new_members:
{chr(10).join(new_member_lines) if new_member_lines else "  # none today"}

churned_members:
{chr(10).join(f"  - {u}" for u in churned_usernames) if churned_usernames else "  # none today"}

activity_feed:
{chr(10).join(activity_lines) if activity_lines else "  # no activity captured"}
"""

    write_member_activity(content, run_date=today)
    logger.info("member-activity.md written for %s", today)
