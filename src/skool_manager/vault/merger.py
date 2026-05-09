"""
vault/merger.py — Merge scraped Skool member data into the persistent member DB.

This is the most critical module in the vault layer. It handles:
  - New member detection (first_seen_date = today → NEW_MEMBER)
  - Bootstrap guard: members older than drip window → ACTIVE on first run
  - Churn detection: members absent from scrape → CHURNED
  - Activity feed integration: updates last_activity_date, handles STALLED → RE_ENGAGED
  - Field preservation: tracking fields (stage, buckets, DM history) are NEVER overwritten

Final signature (Gap #13 in architecture plan):
  merge_scraped_into_db(
      scraped, existing_db, today,
      activity_feed=None,
      drip_sequence_days=7,
  ) -> tuple[list[dict], list[str], list[str]]
  Returns: (merged_members, new_usernames, churned_usernames)
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

from skool_manager.models import MemberStage


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _parse_date(date_str: str | None) -> date | None:
    """Parse YYYY-MM-DD string to date object. Returns None on failure."""
    if not date_str:
        return None
    try:
        return date.fromisoformat(str(date_str))
    except (ValueError, TypeError):
        return None


def _new_member_record(
    scraped_entry: dict[str, Any],
    today: str,
    drip_sequence_days: int = 7,
) -> dict[str, Any]:
    """Create a fresh member record from a scraped entry.

    Bootstrap guard (Gap #3): If skool_join_date indicates membership older
    than the drip window, stage is set to ACTIVE instead of NEW_MEMBER.
    This prevents day-1 first-run from sending welcome DMs to veteran members.
    """
    username = scraped_entry["username"]
    join_date_str = scraped_entry.get("join_date") or scraped_entry.get("skool_join_date")

    # Bootstrap guard: check if member is older than drip window
    today_dt = _parse_date(today) or date.today()
    join_dt = _parse_date(join_date_str)

    if join_dt is not None and (today_dt - join_dt).days > drip_sequence_days:
        # Long-standing member encountered on first scrape — initialize as ACTIVE
        initial_stage = MemberStage.ACTIVE.value
    else:
        # Genuinely new (or unknown join date — treat conservatively as new)
        initial_stage = MemberStage.NEW_MEMBER.value

    return {
        "username": username,
        "display_name": scraped_entry.get("display_name", username),
        "profile_url": scraped_entry.get("profile_url", ""),
        "skool_join_date": join_date_str,
        "first_seen_date": today,          # Set once, never updated
        "stage": initial_stage,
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
        "notes": "",
    }


def _apply_activity_update(
    record: dict[str, Any],
    activity_by_username: dict[str, dict[str, Any]],
    today: str,
) -> dict[str, Any]:
    """Update last_activity_date from activity feed; handle STALLED -> RE_ENGAGED.

    Activity feed entry format: {username, last_post_date, ...}
    Only updates if activity feed has a more recent date than current record.
    """
    username = record["username"]
    activity = activity_by_username.get(username)
    if not activity:
        return record

    new_activity_date = activity.get("last_post_date") or activity.get("last_activity_date")
    if not new_activity_date:
        return record

    existing_activity = record.get("last_activity_date")
    existing_dt = _parse_date(existing_activity)
    new_dt = _parse_date(str(new_activity_date))

    if new_dt is None:
        return record

    if existing_dt is None or new_dt > existing_dt:
        record["last_activity_date"] = str(new_activity_date)

        # STALLED -> RE_ENGAGED transition: if member just posted and was stalled
        if record.get("stage") == MemberStage.STALLED.value:
            record["stage"] = MemberStage.RE_ENGAGED.value
            record["re_engaged_since"] = today
            record["stalled_since"] = None   # Clear stall marker

    return record


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def merge_scraped_into_db(
    scraped: list[dict[str, Any]],
    existing_db: list[dict[str, Any]],
    today: str,
    activity_feed: list[dict[str, Any]] | None = None,
    drip_sequence_days: int = 7,
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    """Merge fresh scrape results into the persistent member database.

    Args:
        scraped: Members from Skool Members tab scrape.
                 Each entry: {username, display_name, join_date, profile_url}
        existing_db: Current members from vault/data/<group>-members.md
        today: Today's date as YYYY-MM-DD string
        activity_feed: Optional activity data from Skool feed scrape.
                       Each entry: {username, last_post_date}
                       Used to update last_activity_date and detect re-engagement.
        drip_sequence_days: Drip window for bootstrap guard (from config).

    Returns:
        (merged_members, new_usernames, churned_usernames)
        - merged_members: complete updated member list (replaces DB)
        - new_usernames: usernames that appeared for the first time today
          (stage=NEW_MEMBER only — bootstrap guard may exclude some)
        - churned_usernames: usernames in existing_db but absent from scrape,
          now marked CHURNED (excludes already-GRADUATED and already-CHURNED)

    Merge rules:
        - Fields ALWAYS updated from scrape: display_name, profile_url, skool_join_date
        - Fields NEVER overwritten from scrape: stage, buckets, drip_day, drip_started_at,
          stalled_since, re_engaged_since, last_dm_sent_date, welcome_dm_sent_at,
          intake_call_attended, custom_kpis, notes, first_seen_date
        - first_seen_date is set ONCE on creation, never updated
        - last_activity_date is updated from activity_feed if more recent
    """
    existing_by_username: dict[str, dict[str, Any]] = {
        m["username"]: m for m in existing_db
    }
    scraped_usernames: set[str] = {s["username"] for s in scraped}

    # Build activity lookup for O(1) access
    activity_by_username: dict[str, dict[str, Any]] = {}
    if activity_feed:
        for entry in activity_feed:
            uname = entry.get("username")
            if uname:
                activity_by_username[uname] = entry

    merged: list[dict[str, Any]] = []
    new_usernames: list[str] = []

    # -----------------------------------------------------------------------
    # Pass 1: Process all scraped members
    # -----------------------------------------------------------------------
    for s in scraped:
        username = s["username"]

        if username in existing_by_username:
            # Existing member — update only the scrape-provided fields
            rec = existing_by_username[username].copy()

            # Always update from scrape
            rec["display_name"] = s.get("display_name", rec.get("display_name", username))
            rec["profile_url"] = s.get("profile_url", rec.get("profile_url", ""))
            join_date = s.get("join_date") or s.get("skool_join_date")
            if join_date:
                rec["skool_join_date"] = join_date

            # Update activity if feed provided
            rec = _apply_activity_update(rec, activity_by_username, today)

        else:
            # New member — create fresh record
            rec = _new_member_record(s, today, drip_sequence_days)

            # Apply activity feed for new members too (edge case: member posted same day)
            rec = _apply_activity_update(rec, activity_by_username, today)

            # Only report as "new" if stage was set to NEW_MEMBER (bootstrap guard)
            if rec["stage"] == MemberStage.NEW_MEMBER.value:
                new_usernames.append(username)

        merged.append(rec)

    # -----------------------------------------------------------------------
    # Pass 2: Churn detection (Gap #2)
    # Members in existing_db absent from today's scrape → CHURNED
    # -----------------------------------------------------------------------
    terminal_stages = {MemberStage.GRADUATED.value, MemberStage.CHURNED.value}
    churned_usernames: list[str] = []

    for username, existing_rec in existing_by_username.items():
        if username not in scraped_usernames:
            if existing_rec.get("stage") not in terminal_stages:
                # Mark as churned — preserve all other tracking data
                churned_rec = existing_rec.copy()
                churned_rec["stage"] = MemberStage.CHURNED.value
                churned_usernames.append(username)
                merged.append(churned_rec)
            else:
                # Already GRADUATED or CHURNED — keep as-is, include in merged
                merged.append(existing_rec.copy())

    return merged, new_usernames, churned_usernames


# ---------------------------------------------------------------------------
# Stage progression helpers (used by eod-agent when applying bucket-updates)
# ---------------------------------------------------------------------------


def detect_stalled_members(
    members: list[dict[str, Any]],
    today: str,
    stall_threshold_days: int = 2,
) -> list[str]:
    """Return usernames of members who should transition to STALLED.

    Conditions:
    - Current stage is ACTIVE or RE_ENGAGED
    - last_activity_date is set AND today - last_activity_date > stall_threshold_days
    """
    today_dt = _parse_date(today) or date.today()
    stalled: list[str] = []

    for m in members:
        stage = m.get("stage", "")
        if stage not in (MemberStage.ACTIVE.value, MemberStage.RE_ENGAGED.value):
            continue

        last_active = _parse_date(m.get("last_activity_date"))
        if last_active is None:
            continue

        days_since = (today_dt - last_active).days
        if days_since > stall_threshold_days:
            stalled.append(m["username"])

    return stalled


def detect_indoctrination_complete(
    members: list[dict[str, Any]],
    drip_sequence_days: int = 7,
) -> list[str]:
    """Return usernames of INDOCTRINATING members who have completed the drip.

    Condition: drip_day >= drip_sequence_days
    """
    graduated: list[str] = []
    for m in members:
        if m.get("stage") != MemberStage.INDOCTRINATING.value:
            continue
        if m.get("drip_day", 0) >= drip_sequence_days:
            graduated.append(m["username"])
    return graduated


def detect_intake_call_attendees(
    members: list[dict[str, Any]],
    call_notes_text: str,
) -> list[str]:
    """Return usernames of members who attended the intake call today.

    Matches call_notes_text against each member's display_name and username
    using word-boundary regex (case-insensitive).

    Gap #11: substring match with re.search + word boundaries.
    """
    attended: list[str] = []
    for m in members:
        if m.get("intake_call_attended"):
            continue  # Already marked

        # Check display_name first, then username
        for name in (m.get("display_name", ""), m.get("username", "")):
            if not name:
                continue
            pattern = r"\b" + re.escape(name) + r"\b"
            if re.search(pattern, call_notes_text, re.IGNORECASE):
                attended.append(m["username"])
                break

    return attended
