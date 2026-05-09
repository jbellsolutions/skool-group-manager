"""
vault/context.py — Build the runtime context document injected into agent prompts.

Ported from SuperAgent's skool_group_context.py pattern. Assembles a structured
Markdown document from:
  - Group config
  - Today's member activity (new/active/stalled members)
  - Member DB summary stats
  - DM budget status
  - Recent content history (dedup guard)
  - Today's call notes (if any)
  - Resource health status (if run recently)

Agents receive this context document at the start of every run via the orchestrator.
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Any

import yaml

from skool_manager.config import AppConfig
from skool_manager.models import Member, MemberStage
from skool_manager.vault.reader import (
    load_content_history,
    load_members_db,
    read_call_notes,
    read_dm_sent,
    read_member_activity,
    read_run_file,
)


# ---------------------------------------------------------------------------
# Context builder
# ---------------------------------------------------------------------------


def build_context(
    cfg: AppConfig,
    run_date: str | date | None = None,
    include_members_summary: bool = True,
) -> str:
    """Build the full context document for the current run.

    Returns a Markdown string suitable for injection into agent system prompts.
    Includes group config, member stats, activity summary, content history, and call notes.
    """
    today = run_date or date.today()
    if isinstance(today, date):
        today_str = today.isoformat()
    else:
        today_str = today

    sections: list[str] = []

    # -----------------------------------------------------------------------
    # Header
    # -----------------------------------------------------------------------
    sections.append(f"# Skool Group Manager — Runtime Context\n\nDate: {today_str}")

    # -----------------------------------------------------------------------
    # Group + Operator
    # -----------------------------------------------------------------------
    sections.append(
        f"""## Group
- **Name**: {cfg.group.name}
- **URL**: {cfg.group.skool_url}
- **Timezone**: {cfg.group.timezone}
- **Operator**: {cfg.operator.name} ({cfg.operator.brand_name})"""
    )

    # -----------------------------------------------------------------------
    # Feature flags (so agents know what's enabled)
    # -----------------------------------------------------------------------
    feat = cfg.features
    flags = [
        f"- comment_engagement: {'✓' if feat.comment_engagement else '✗'}",
        f"- indoctrination_drip: {'✓' if feat.indoctrination_drip else '✗'}",
        f"- cold_recruiting: {'✓' if feat.cold_recruiting else '✗'}",
        f"- exa_content_research: {'✓' if feat.exa_content_research else '✗'}",
        f"- moderation: {'✓' if feat.moderation else '✗'}",
        f"- resource_health_check: {'✓' if feat.resource_health_check else '✗'}",
    ]
    sections.append("## Feature Flags\n" + "\n".join(flags))

    # -----------------------------------------------------------------------
    # Content config
    # -----------------------------------------------------------------------
    sections.append(
        f"""## Content Voice
- **Tone**: {cfg.content.tone}
- **Morning post time**: {cfg.content.morning_post_time}
- **Afternoon posts**: {', '.join(cfg.content.afternoon_post_times)}

### Post Voice
{cfg.content.post_voice or '(no custom voice set)'}

### Post Topics
{_format_list(cfg.content.post_topics) or '(no topics configured)'}"""
    )

    # -----------------------------------------------------------------------
    # Recent content history (dedup guard)
    # -----------------------------------------------------------------------
    content_history = load_content_history(cfg.vault.content_log_path, limit=10)
    if content_history:
        history_lines = "\n".join(f"- {t}" for t in content_history)
        sections.append(
            f"## Recent Content (do not repeat these topics)\n{history_lines}"
        )
    else:
        sections.append("## Recent Content\n(no history yet)")

    # -----------------------------------------------------------------------
    # Member DB summary
    # -----------------------------------------------------------------------
    if include_members_summary:
        members = load_members_db(cfg.vault.member_log_path)
        if members:
            summary = _build_member_summary(members, today_str, cfg)
            sections.append(summary)
        else:
            sections.append(
                "## Members\n(no member database yet — scrape-agent should populate this)"
            )

    # -----------------------------------------------------------------------
    # Today's member activity
    # -----------------------------------------------------------------------
    activity_text = read_member_activity(run_date)
    if activity_text:
        sections.append(f"## Today's Member Activity\n{activity_text}")
    else:
        sections.append("## Today's Member Activity\n(not yet scraped today)")

    # -----------------------------------------------------------------------
    # DM budget status
    # -----------------------------------------------------------------------
    dm_sent_today = read_dm_sent(run_date)
    cap = cfg.recruiting.daily_outreach_target
    remaining = max(0, cap - len(dm_sent_today))
    sections.append(
        f"""## DM Budget
- **Daily cap**: {cap}
- **Sent today**: {len(dm_sent_today)}
- **Remaining**: {remaining}
- **Members DM'd today**: {', '.join(sorted(dm_sent_today)) or '(none yet)'}"""
    )

    # -----------------------------------------------------------------------
    # Engagement config
    # -----------------------------------------------------------------------
    sections.append(
        f"""## Engagement Config
- **Intake call**: {cfg.engagement.intake_call_time} ({cfg.engagement.intake_call_platform})
- **Follow-up**: {cfg.engagement.follow_up_hours}h after welcome DM
- **Drip sequence**: {cfg.engagement.drip_sequence_days} days
- **Welcome DM template**: {cfg.recruiting.welcome_dm_template}
- **Drip templates**: {cfg.engagement.drip_templates_path}"""
    )

    # -----------------------------------------------------------------------
    # JAP config
    # -----------------------------------------------------------------------
    sections.append(
        f"""## JAP (Job Attainment Program) Config
- **Stall threshold**: {cfg.jap.stall_threshold_days} days without activity
- **Re-engage threshold**: {cfg.jap.re_engage_threshold_days} days
- **KPI fields**: {', '.join(cfg.jap.kpi_fields)}"""
    )

    # -----------------------------------------------------------------------
    # Call notes (if available today)
    # -----------------------------------------------------------------------
    call_notes = read_call_notes(run_date)
    if call_notes:
        sections.append(f"## Today's Call Notes\n{call_notes}")

    # -----------------------------------------------------------------------
    # Resources
    # -----------------------------------------------------------------------
    if cfg.resources.links:
        link_lines = "\n".join(
            f"- [{lnk.label}]({lnk.url})" for lnk in cfg.resources.links
        )
        sections.append(f"## Resources\n{link_lines}")

        # Include last resources check if available
        resources_status = read_run_file("resources-agent", run_date)
        if resources_status:
            sections.append(f"## Resources Health (last check)\n{resources_status}")

    # -----------------------------------------------------------------------
    # Unbreakable constraints reminder
    # -----------------------------------------------------------------------
    sections.append(
        f"""## Unbreakable Constraints
- CAPTCHA → create PendingAction; never bypass
- DM cap hard-enforced at {cap}/day
- Skool credentials only from env vars — never in config or code
- One DM per member per day (check dm-sent.txt before every send)
- No concurrent writes to members.md — eod-agent applies all updates atomically
- 3 consecutive auth failures → halt all browser agents + Slack alert
- comment-on-post does NOT count against DM cap
- merger.py NEVER overwrites tracking fields (stage, buckets, drip history)"""
    )

    return "\n\n".join(sections)


# ---------------------------------------------------------------------------
# Member summary builder
# ---------------------------------------------------------------------------


def _build_member_summary(
    members: list[Member],
    today_str: str,
    cfg: AppConfig,
) -> str:
    """Build a compact member database summary section."""
    from skool_manager.vault.merger import _parse_date, detect_stalled_members

    stage_counts: dict[str, int] = {}
    new_today: list[str] = []
    need_followup: list[str] = []
    drip_today: list[dict[str, Any]] = []

    from datetime import datetime

    now = datetime.utcnow()

    for m in members:
        stage = m.stage.value if isinstance(m.stage, MemberStage) else str(m.stage)
        stage_counts[stage] = stage_counts.get(stage, 0) + 1

        if m.first_seen_date == today_str:
            new_today.append(m.username)

        # 48h follow-up check
        if m.welcome_dm_sent_at and not m.intake_call_attended:
            try:
                sent_at = datetime.fromisoformat(m.welcome_dm_sent_at.rstrip("Z"))
                hours_since = (now - sent_at).total_seconds() / 3600
                if hours_since >= cfg.engagement.follow_up_hours:
                    need_followup.append(m.username)
            except (ValueError, AttributeError):
                pass

        # Drip candidates today
        if (
            m.stage in (MemberStage.INDOCTRINATING,)
            or (isinstance(m.stage, str) and m.stage == MemberStage.INDOCTRINATING.value)
        ):
            drip_today.append({"username": m.username, "drip_day": m.drip_day})

    total = len(members)
    stage_lines = "\n".join(
        f"  - {stage}: {count}" for stage, count in sorted(stage_counts.items())
    )

    lines = [
        f"## Members Database",
        f"- **Total**: {total}",
        f"- **Stage breakdown**:\n{stage_lines}",
    ]

    if new_today:
        lines.append(f"- **New today**: {', '.join(new_today)}")

    if need_followup:
        lines.append(
            f"- **Need 48h follow-up** (welcome DM sent ≥{cfg.engagement.follow_up_hours}h ago): "
            + ", ".join(need_followup)
        )

    if drip_today:
        drip_summary = ", ".join(
            f"{d['username']} (day {d['drip_day']})" for d in drip_today[:10]
        )
        if len(drip_today) > 10:
            drip_summary += f" (+{len(drip_today) - 10} more)"
        lines.append(f"- **In drip sequence**: {drip_summary}")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _format_list(items: list[str]) -> str:
    return "\n".join(f"- {item}" for item in items)


# ---------------------------------------------------------------------------
# Convenience: write context to vault/projects/
# ---------------------------------------------------------------------------


def write_context_to_vault(
    cfg: AppConfig,
    run_date: str | date | None = None,
) -> Path:
    """Build context and write to vault/projects/<slug>/context.md.

    Called by scripts/build_context.py and by hermes.py at run start.
    Returns the path written.
    """
    today = run_date or date.today()
    if isinstance(today, date):
        today_str = today.isoformat()
    else:
        today_str = today

    context_text = build_context(cfg, run_date=run_date)

    out_dir = Path("vault/projects") / cfg.group.slug
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "context.md"
    path.write_text(context_text)
    return path
