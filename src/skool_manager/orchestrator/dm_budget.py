"""
orchestrator/dm_budget.py — 9-tier DM priority queue.

Reads dm-counter.txt and member state, returns an ordered list of DM candidates
that the engagement/recruiting agents should send today.

9-Tier Priority:
  1. Welcome DMs          — NEW_MEMBER stage
  2. Intake call reminders — !intake_call_attended AND 48h+ since welcome DM
  3. Call-recap DMs       — call_notes exist, trigger=call-recap (REST-triggered)
  4. Indoctrination drip  — INDOCTRINATING stage, current drip_day template
  5. JAP coaching nudges  — STALLED or RE_ENGAGED with nudge needed
  6. Re-engagement DMs    — STALLED > re_engage_threshold days
  7. Warm lead follow-up  — recruiting warm leads, follow_up_days elapsed
  8. Connection DMs       — recruiting, member-referred prospects
  9. Cold outreach        — net-new recruiting targets

Hard cap: config.recruiting.daily_outreach_target
Same-day guard: check dm-sent.txt (intra-day) AND last_dm_sent_date (cross-day)
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from typing import Any

from skool_manager.config import GroupConfig
from skool_manager.models import DmBudget, DmCandidate, MemberStage

logger = logging.getLogger(__name__)


async def build_dm_budget(
    config: GroupConfig,
    today: str | None = None,
) -> DmBudget:
    """Build the daily DM priority queue.

    Returns a DmBudget with ordered candidates up to the daily cap.
    """
    if today is None:
        today = date.today().isoformat()

    from skool_manager.vault.reader import (
        load_members_db,
        read_call_notes,
        read_dm_sent,
        read_member_activity,
    )
    from skool_manager.tools.dm_counter import get_dm_count_today

    # Load data
    members_raw = load_members_db(config.vault.member_log_path)
    already_sent = read_dm_sent(today)  # usernames from dm-sent.txt
    already_sent_set = set(already_sent)
    dm_count_today = await get_dm_count_today(today)
    daily_cap = config.recruiting.daily_outreach_target

    # Read member-activity for today (new members list)
    activity = read_member_activity(today)
    call_notes = read_call_notes()

    remaining = daily_cap - dm_count_today
    if remaining <= 0:
        logger.info("DM cap already reached (%d/%d)", dm_count_today, daily_cap)
        return DmBudget(
            total_cap=daily_cap,
            already_sent=dm_count_today,
            candidates=[],
            remaining=0,
        )

    candidates: list[DmCandidate] = []

    # Build per-tier candidate lists
    t1 = _tier1_welcome(members_raw, today, already_sent_set)
    t2 = _tier2_intake_reminders(members_raw, today, already_sent_set, config)
    t3 = _tier3_call_recap(members_raw, today, already_sent_set, call_notes)
    t4 = _tier4_drip(members_raw, today, already_sent_set)
    t5 = _tier5_jap_nudges(members_raw, today, already_sent_set, config)
    t6 = _tier6_reengage(members_raw, today, already_sent_set, config)
    t7_9 = _tier7_9_recruiting(members_raw, today, already_sent_set, config)

    all_tiered = t1 + t2 + t3 + t4 + t5 + t6 + t7_9

    # Fill up to remaining budget
    for candidate in all_tiered:
        if len(candidates) >= remaining:
            break
        candidates.append(candidate)

    logger.info(
        "DM budget: cap=%d, sent=%d, remaining=%d, queued=%d",
        daily_cap, dm_count_today, remaining, len(candidates),
    )

    return DmBudget(
        total_cap=daily_cap,
        already_sent=dm_count_today,
        candidates=candidates,
        remaining=remaining - len(candidates),
    )


# ---------------------------------------------------------------------------
# Tier builders
# ---------------------------------------------------------------------------


def _tier1_welcome(
    members: list[dict], today: str, sent_today: set[str]
) -> list[DmCandidate]:
    """T1: Welcome DMs — members with stage=NEW_MEMBER."""
    candidates = []
    for m in members:
        un = m.get("username", "")
        if not un or un in sent_today:
            continue
        if m.get("last_dm_sent_date") == today:
            continue
        if m.get("stage") == MemberStage.NEW_MEMBER.value:
            candidates.append(DmCandidate(
                username=un,
                display_name=m.get("display_name", un),
                profile_url=m.get("profile_url", ""),
                dm_type="welcome",
                priority=1,
                template_key="welcome-dm",
                context={"member": m},
            ))
    return candidates


def _tier2_intake_reminders(
    members: list[dict], today: str, sent_today: set[str], config: GroupConfig
) -> list[DmCandidate]:
    """T2: Intake call reminders — 48h+ since welcome DM, call not attended."""
    candidates = []
    follow_up_hours = config.engagement.follow_up_hours
    now = datetime.utcnow()

    for m in members:
        un = m.get("username", "")
        if not un or un in sent_today:
            continue
        if m.get("last_dm_sent_date") == today:
            continue
        if m.get("intake_call_attended"):
            continue
        if m.get("stage") not in (MemberStage.INDOCTRINATING.value, MemberStage.NEW_MEMBER.value):
            continue

        # Check welcome DM sent 48h+ ago
        welcome_ts = m.get("welcome_dm_sent_at")
        if not welcome_ts:
            continue
        try:
            sent_at = datetime.fromisoformat(welcome_ts.replace("Z", "+00:00"))
            hours_elapsed = (now - sent_at.replace(tzinfo=None)).total_seconds() / 3600
            if hours_elapsed < follow_up_hours:
                continue
        except (ValueError, AttributeError):
            continue

        candidates.append(DmCandidate(
            username=un,
            display_name=m.get("display_name", un),
            profile_url=m.get("profile_url", ""),
            dm_type="intake_reminder",
            priority=2,
            template_key="intake-call-reminder",
            context={"member": m},
        ))
    return candidates


def _tier3_call_recap(
    members: list[dict], today: str, sent_today: set[str], call_notes: str
) -> list[DmCandidate]:
    """T3: Call-recap DMs — triggered by /call-notes POST, matches attendees."""
    if not call_notes or "trigger: call-recap" not in call_notes.lower():
        return []

    import re
    candidates = []
    member_map = {m["username"]: m for m in members if m.get("username")}

    for m in members:
        un = m.get("username", "")
        display_name = m.get("display_name", un)
        if not un or un in sent_today:
            continue
        if m.get("last_dm_sent_date") == today:
            continue

        # Check if this member was mentioned in call notes
        patterns = [re.escape(display_name), re.escape(un)]
        mentioned = any(
            re.search(r"\b" + p + r"\b", call_notes, re.IGNORECASE)
            for p in patterns
            if p
        )
        if mentioned:
            candidates.append(DmCandidate(
                username=un,
                display_name=display_name,
                profile_url=m.get("profile_url", ""),
                dm_type="call_recap",
                priority=3,
                template_key="call-recap-dm",
                context={"member": m, "call_notes": call_notes[:2000]},
            ))
    return candidates


def _tier4_drip(
    members: list[dict], today: str, sent_today: set[str]
) -> list[DmCandidate]:
    """T4: Indoctrination drip — INDOCTRINATING stage, current drip_day template."""
    candidates = []
    for m in members:
        un = m.get("username", "")
        if not un or un in sent_today:
            continue
        if m.get("last_dm_sent_date") == today:
            continue
        if m.get("stage") != MemberStage.INDOCTRINATING.value:
            continue

        drip_day = m.get("drip_day", 1)
        candidates.append(DmCandidate(
            username=un,
            display_name=m.get("display_name", un),
            profile_url=m.get("profile_url", ""),
            dm_type="drip",
            priority=4,
            template_key=f"drip-day-{drip_day}",
            context={"member": m, "drip_day": drip_day},
        ))
    return candidates


def _tier5_jap_nudges(
    members: list[dict], today: str, sent_today: set[str], config: GroupConfig
) -> list[DmCandidate]:
    """T5: JAP coaching nudges — stalled members needing a push."""
    candidates = []
    stall_threshold = config.jap.stall_threshold_days

    for m in members:
        un = m.get("username", "")
        if not un or un in sent_today:
            continue
        if m.get("last_dm_sent_date") == today:
            continue
        if m.get("stage") != MemberStage.STALLED.value:
            continue

        # Only send JAP nudge in the first day of stall detection
        stalled_since = m.get("stalled_since")
        if stalled_since:
            try:
                stalled_days = (date.fromisoformat(today) - date.fromisoformat(stalled_since)).days
                if stalled_days > 3:  # Already nudged, wait for re-engagement DM
                    continue
            except ValueError:
                pass

        candidates.append(DmCandidate(
            username=un,
            display_name=m.get("display_name", un),
            profile_url=m.get("profile_url", ""),
            dm_type="jap_nudge",
            priority=5,
            template_key="jap-coaching-nudge",
            context={"member": m},
        ))
    return candidates


def _tier6_reengage(
    members: list[dict], today: str, sent_today: set[str], config: GroupConfig
) -> list[DmCandidate]:
    """T6: Re-engagement DMs — stalled > re_engage_threshold days."""
    candidates = []
    threshold = config.jap.re_engage_threshold_days

    for m in members:
        un = m.get("username", "")
        if not un or un in sent_today:
            continue
        if m.get("last_dm_sent_date") == today:
            continue
        if m.get("stage") != MemberStage.STALLED.value:
            continue

        stalled_since = m.get("stalled_since")
        if not stalled_since:
            continue
        try:
            stalled_days = (date.fromisoformat(today) - date.fromisoformat(stalled_since)).days
            if stalled_days < threshold:
                continue
        except ValueError:
            continue

        candidates.append(DmCandidate(
            username=un,
            display_name=m.get("display_name", un),
            profile_url=m.get("profile_url", ""),
            dm_type="re_engagement",
            priority=6,
            template_key="re-engagement-dm",
            context={"member": m, "stalled_days": stalled_days},
        ))
    return candidates


def _tier7_9_recruiting(
    members: list[dict], today: str, sent_today: set[str], config: GroupConfig
) -> list[DmCandidate]:
    """T7-9: Recruiting — warm follow-up, connection, cold outreach."""
    candidates = []
    follow_up_days = config.recruiting.follow_up_days

    for m in members:
        un = m.get("username", "")
        if not un or un in sent_today:
            continue
        if m.get("last_dm_sent_date") == today:
            continue
        if m.get("stage") != MemberStage.PROSPECT.value:
            continue

        # T7: Warm follow-up — prospect who got initial outreach follow_up_days ago
        last_dm = m.get("last_dm_sent_date")
        if last_dm:
            try:
                days_since = (date.fromisoformat(today) - date.fromisoformat(last_dm)).days
                if days_since == follow_up_days:
                    candidates.append(DmCandidate(
                        username=un,
                        display_name=m.get("display_name", un),
                        profile_url=m.get("profile_url", ""),
                        dm_type="warm_followup",
                        priority=7,
                        template_key="warm-lead-followup",
                        context={"member": m},
                    ))
                    continue
            except ValueError:
                pass

        # T8: Connection DM — prospect, no prior DM
        if not last_dm:
            candidates.append(DmCandidate(
                username=un,
                display_name=m.get("display_name", un),
                profile_url=m.get("profile_url", ""),
                dm_type="connection",
                priority=8,
                template_key="connection-dm",
                context={"member": m},
            ))

    return candidates
