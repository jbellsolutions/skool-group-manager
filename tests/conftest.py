"""
tests/conftest.py — Shared fixtures for all test modules.
"""

from __future__ import annotations

import pytest


def make_scraped_entry(
    username: str,
    display_name: str | None = None,
    join_date: str = "2026-05-01",
    profile_url: str = "",
) -> dict:
    return {
        "username": username,
        "display_name": display_name or username.title(),
        "join_date": join_date,
        "profile_url": profile_url or f"https://www.skool.com/@{username}",
    }


def make_member_record(
    username: str,
    stage: str = "ACTIVE",
    first_seen_date: str = "2026-04-01",
    join_date: str = "2026-04-01",
    last_dm_sent_date: str | None = None,
    welcome_dm_sent_at: str | None = None,
    drip_day: int = 0,
    last_activity_date: str | None = None,
    stalled_since: str | None = None,
    intake_call_attended: bool = False,
) -> dict:
    return {
        "username": username,
        "display_name": username.title(),
        "profile_url": f"https://www.skool.com/@{username}",
        "skool_join_date": join_date,
        "first_seen_date": first_seen_date,
        "stage": stage,
        "buckets": [],
        "drip_day": drip_day,
        "drip_started_at": None,
        "stalled_since": stalled_since,
        "re_engaged_since": None,
        "last_activity_date": last_activity_date,
        "last_dm_sent_date": last_dm_sent_date,
        "welcome_dm_sent_at": welcome_dm_sent_at,
        "intake_call_attended": intake_call_attended,
        "custom_kpis": {},
        "notes": "",
    }
