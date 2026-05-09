"""
tests/test_member_merger.py — Critical tests for merge_scraped_into_db().

Covers:
  - New member creation (stage=NEW_MEMBER, first_seen_date=today)
  - Existing member merge (tracking fields preserved, scrape fields updated)
  - Bootstrap guard (veteran members → ACTIVE on first run)
  - Churn detection (absent from scrape → CHURNED)
  - Churn exclusion (already GRADUATED/CHURNED not double-marked)
  - Activity feed integration (last_activity_date updated)
  - STALLED → RE_ENGAGED transition via activity feed
  - Multiple simultaneous cases
  - Empty inputs
  - Return tuple structure
"""

from __future__ import annotations

import pytest

from skool_manager.vault.merger import (
    detect_intake_call_attendees,
    detect_stalled_members,
    merge_scraped_into_db,
)
from tests.conftest import make_member_record, make_scraped_entry

TODAY = "2026-05-08"
YESTERDAY = "2026-05-07"
LAST_WEEK = "2026-05-01"
MONTH_AGO = "2026-04-08"


# ---------------------------------------------------------------------------
# Basic merge behavior
# ---------------------------------------------------------------------------


class TestMergeBasics:
    def test_returns_three_tuple(self):
        merged, new_users, churned = merge_scraped_into_db([], [], TODAY)
        assert isinstance(merged, list)
        assert isinstance(new_users, list)
        assert isinstance(churned, list)

    def test_empty_inputs(self):
        merged, new_users, churned = merge_scraped_into_db([], [], TODAY)
        assert merged == []
        assert new_users == []
        assert churned == []

    def test_empty_existing_single_new_member(self):
        scraped = [make_scraped_entry("jdoe", join_date=TODAY)]
        merged, new_users, churned = merge_scraped_into_db(scraped, [], TODAY)

        assert len(merged) == 1
        assert merged[0]["username"] == "jdoe"
        assert merged[0]["stage"] == "NEW_MEMBER"
        assert merged[0]["first_seen_date"] == TODAY
        assert "jdoe" in new_users
        assert churned == []

    def test_new_member_fields_initialized(self):
        scraped = [make_scraped_entry("jdoe", join_date=TODAY)]
        merged, _, _ = merge_scraped_into_db(scraped, [], TODAY)
        rec = merged[0]

        assert rec["buckets"] == []
        assert rec["drip_day"] == 0
        assert rec["drip_started_at"] is None
        assert rec["last_dm_sent_date"] is None
        assert rec["welcome_dm_sent_at"] is None
        assert rec["intake_call_attended"] is False
        assert rec["custom_kpis"] == {}
        assert rec["notes"] == ""
        assert rec["stalled_since"] is None
        assert rec["re_engaged_since"] is None

    def test_display_name_and_profile_url_set(self):
        scraped = [
            make_scraped_entry("jdoe", display_name="John Doe",
                               profile_url="https://www.skool.com/@jdoe")
        ]
        merged, _, _ = merge_scraped_into_db(scraped, [], TODAY)
        assert merged[0]["display_name"] == "John Doe"
        assert merged[0]["profile_url"] == "https://www.skool.com/@jdoe"


# ---------------------------------------------------------------------------
# Existing member — tracking field preservation
# ---------------------------------------------------------------------------


class TestExistingMemberPreservation:
    def test_existing_member_stage_preserved(self):
        existing = [make_member_record("jdoe", stage="INDOCTRINATING")]
        scraped = [make_scraped_entry("jdoe")]
        merged, new_users, _ = merge_scraped_into_db(scraped, existing, TODAY)

        assert len(merged) == 1
        assert merged[0]["stage"] == "INDOCTRINATING"
        assert "jdoe" not in new_users   # Already exists — not "new"

    def test_existing_member_drip_day_preserved(self):
        existing = [make_member_record("jdoe", stage="INDOCTRINATING", drip_day=4)]
        scraped = [make_scraped_entry("jdoe")]
        merged, _, _ = merge_scraped_into_db(scraped, existing, TODAY)
        assert merged[0]["drip_day"] == 4

    def test_existing_member_last_dm_sent_date_preserved(self):
        existing = [make_member_record("jdoe", last_dm_sent_date=YESTERDAY)]
        scraped = [make_scraped_entry("jdoe")]
        merged, _, _ = merge_scraped_into_db(scraped, existing, TODAY)
        assert merged[0]["last_dm_sent_date"] == YESTERDAY

    def test_existing_member_welcome_dm_sent_at_preserved(self):
        existing = [make_member_record("jdoe", welcome_dm_sent_at="2026-05-07T08:15:00Z")]
        scraped = [make_scraped_entry("jdoe")]
        merged, _, _ = merge_scraped_into_db(scraped, existing, TODAY)
        assert merged[0]["welcome_dm_sent_at"] == "2026-05-07T08:15:00Z"

    def test_existing_member_intake_call_attended_preserved(self):
        existing = [make_member_record("jdoe", intake_call_attended=True)]
        scraped = [make_scraped_entry("jdoe")]
        merged, _, _ = merge_scraped_into_db(scraped, existing, TODAY)
        assert merged[0]["intake_call_attended"] is True

    def test_existing_member_notes_preserved(self):
        existing = [make_member_record("jdoe")]
        existing[0]["notes"] = "This member is a high-value prospect."
        scraped = [make_scraped_entry("jdoe")]
        merged, _, _ = merge_scraped_into_db(scraped, existing, TODAY)
        assert merged[0]["notes"] == "This member is a high-value prospect."

    def test_existing_member_custom_kpis_preserved(self):
        existing = [make_member_record("jdoe")]
        existing[0]["custom_kpis"] = {"emails_sent": 10, "interviews_booked": 2}
        scraped = [make_scraped_entry("jdoe")]
        merged, _, _ = merge_scraped_into_db(scraped, existing, TODAY)
        assert merged[0]["custom_kpis"]["emails_sent"] == 10

    def test_existing_member_first_seen_date_not_overwritten(self):
        existing = [make_member_record("jdoe", first_seen_date="2026-04-01")]
        scraped = [make_scraped_entry("jdoe")]
        merged, _, _ = merge_scraped_into_db(scraped, existing, TODAY)
        assert merged[0]["first_seen_date"] == "2026-04-01"

    def test_existing_member_display_name_updated_from_scrape(self):
        existing = [make_member_record("jdoe")]
        existing[0]["display_name"] = "Old Name"
        scraped = [make_scraped_entry("jdoe", display_name="New Name")]
        merged, _, _ = merge_scraped_into_db(scraped, existing, TODAY)
        assert merged[0]["display_name"] == "New Name"

    def test_existing_member_skool_join_date_updated(self):
        existing = [make_member_record("jdoe", join_date="2026-04-01")]
        scraped = [make_scraped_entry("jdoe", join_date="2026-04-01")]
        merged, _, _ = merge_scraped_into_db(scraped, existing, TODAY)
        assert merged[0]["skool_join_date"] == "2026-04-01"


# ---------------------------------------------------------------------------
# Bootstrap guard (Gap #3)
# ---------------------------------------------------------------------------


class TestBootstrapGuard:
    def test_new_member_joined_today_is_new_member(self):
        """Member who joined today → NEW_MEMBER"""
        scraped = [make_scraped_entry("jdoe", join_date=TODAY)]
        merged, new_users, _ = merge_scraped_into_db(
            scraped, [], TODAY, drip_sequence_days=7
        )
        assert merged[0]["stage"] == "NEW_MEMBER"
        assert "jdoe" in new_users

    def test_new_member_joined_within_drip_window_is_new_member(self):
        """Member joined 3 days ago (drip=7) → NEW_MEMBER"""
        scraped = [make_scraped_entry("jdoe", join_date=LAST_WEEK)]
        # LAST_WEEK = 2026-05-01, TODAY = 2026-05-08 → 7 days → NOT > 7 → NEW_MEMBER
        # Actually 7 days == drip_sequence_days, condition is `> drip_sequence_days`
        # So exactly at boundary stays NEW_MEMBER
        merged, new_users, _ = merge_scraped_into_db(
            scraped, [], TODAY, drip_sequence_days=7
        )
        assert merged[0]["stage"] == "NEW_MEMBER"
        assert "jdoe" in new_users

    def test_veteran_member_bootstrapped_as_active(self):
        """Member joined 30 days ago on first scrape → ACTIVE (not NEW_MEMBER)"""
        scraped = [make_scraped_entry("veteran", join_date=MONTH_AGO)]
        # MONTH_AGO = 2026-04-08, TODAY = 2026-05-08 → 30 days > 7 → ACTIVE
        merged, new_users, _ = merge_scraped_into_db(
            scraped, [], TODAY, drip_sequence_days=7
        )
        assert merged[0]["stage"] == "ACTIVE"
        assert "veteran" not in new_users   # Not "new" in the DM-queue sense

    def test_veteran_bootstrapped_active_not_in_new_list(self):
        """Veteran first-seen members are NOT in new_usernames."""
        scraped = [
            make_scraped_entry("veteran", join_date=MONTH_AGO),
            make_scraped_entry("newbie", join_date=TODAY),
        ]
        _, new_users, _ = merge_scraped_into_db(scraped, [], TODAY, drip_sequence_days=7)
        assert "veteran" not in new_users
        assert "newbie" in new_users

    def test_unknown_join_date_treated_as_new_member(self):
        """Member with no join_date → conservative NEW_MEMBER."""
        scraped = [{"username": "unknown", "display_name": "Unknown", "profile_url": ""}]
        merged, new_users, _ = merge_scraped_into_db(scraped, [], TODAY)
        assert merged[0]["stage"] == "NEW_MEMBER"
        assert "unknown" in new_users


# ---------------------------------------------------------------------------
# Churn detection (Gap #2)
# ---------------------------------------------------------------------------


class TestChurnDetection:
    def test_missing_member_marked_churned(self):
        """Member in DB but absent from scrape → CHURNED"""
        existing = [make_member_record("gone")]
        scraped = []   # No one in scrape
        merged, _, churned = merge_scraped_into_db(scraped, existing, TODAY)

        assert len(merged) == 1
        assert merged[0]["username"] == "gone"
        assert merged[0]["stage"] == "CHURNED"
        assert "gone" in churned

    def test_already_graduated_not_re_marked(self):
        """GRADUATED member absent from scrape → stays GRADUATED (not CHURNED)"""
        existing = [make_member_record("grad", stage="GRADUATED")]
        scraped = []
        merged, _, churned = merge_scraped_into_db(scraped, existing, TODAY)

        assert merged[0]["stage"] == "GRADUATED"
        assert "grad" not in churned

    def test_already_churned_not_re_marked(self):
        """CHURNED member absent from scrape → stays CHURNED, not in churned_usernames again"""
        existing = [make_member_record("ex", stage="CHURNED")]
        scraped = []
        merged, _, churned = merge_scraped_into_db(scraped, existing, TODAY)

        assert merged[0]["stage"] == "CHURNED"
        assert "ex" not in churned   # Not double-counted

    def test_churn_preserves_tracking_data(self):
        """Churned record retains all tracking fields."""
        existing = [make_member_record("gone", last_dm_sent_date=YESTERDAY, drip_day=3)]
        scraped = []
        merged, _, _ = merge_scraped_into_db(scraped, existing, TODAY)

        rec = merged[0]
        assert rec["last_dm_sent_date"] == YESTERDAY
        assert rec["drip_day"] == 3

    def test_present_member_not_churned(self):
        """Member present in scrape → not churned"""
        existing = [make_member_record("jdoe")]
        scraped = [make_scraped_entry("jdoe")]
        merged, _, churned = merge_scraped_into_db(scraped, existing, TODAY)

        assert "jdoe" not in churned
        assert merged[0]["stage"] == "ACTIVE"   # Preserved from existing

    def test_mixed_present_and_absent(self):
        """Some members present, some absent — correct classification."""
        existing = [
            make_member_record("present"),
            make_member_record("gone"),
        ]
        scraped = [make_scraped_entry("present")]
        merged, _, churned = merge_scraped_into_db(scraped, existing, TODAY)

        usernames = {m["username"]: m for m in merged}
        assert usernames["present"]["stage"] == "ACTIVE"
        assert usernames["gone"]["stage"] == "CHURNED"
        assert "gone" in churned
        assert "present" not in churned


# ---------------------------------------------------------------------------
# Activity feed integration (Gap #13)
# ---------------------------------------------------------------------------


class TestActivityFeed:
    def test_activity_feed_updates_last_activity_date(self):
        """Activity feed provides a newer date → updates last_activity_date"""
        existing = [make_member_record("jdoe", last_activity_date=YESTERDAY)]
        scraped = [make_scraped_entry("jdoe")]
        activity = [{"username": "jdoe", "last_post_date": TODAY}]

        merged, _, _ = merge_scraped_into_db(scraped, existing, TODAY, activity_feed=activity)
        assert merged[0]["last_activity_date"] == TODAY

    def test_activity_feed_older_date_not_overwritten(self):
        """Activity feed with older date → last_activity_date unchanged"""
        existing = [make_member_record("jdoe", last_activity_date=TODAY)]
        scraped = [make_scraped_entry("jdoe")]
        activity = [{"username": "jdoe", "last_post_date": YESTERDAY}]

        merged, _, _ = merge_scraped_into_db(scraped, existing, TODAY, activity_feed=activity)
        assert merged[0]["last_activity_date"] == TODAY

    def test_no_activity_feed_preserves_existing(self):
        """No activity feed → last_activity_date unchanged"""
        existing = [make_member_record("jdoe", last_activity_date=YESTERDAY)]
        scraped = [make_scraped_entry("jdoe")]

        merged, _, _ = merge_scraped_into_db(scraped, existing, TODAY)
        assert merged[0]["last_activity_date"] == YESTERDAY

    def test_activity_feed_with_no_prior_date(self):
        """Member with no prior activity → activity feed sets it"""
        existing = [make_member_record("jdoe", last_activity_date=None)]
        scraped = [make_scraped_entry("jdoe")]
        activity = [{"username": "jdoe", "last_post_date": TODAY}]

        merged, _, _ = merge_scraped_into_db(scraped, existing, TODAY, activity_feed=activity)
        assert merged[0]["last_activity_date"] == TODAY

    def test_activity_feed_unknown_member_ignored(self):
        """Activity for a member not in scraped/existing → silently ignored"""
        scraped = [make_scraped_entry("jdoe")]
        activity = [{"username": "ghost", "last_post_date": TODAY}]

        merged, _, _ = merge_scraped_into_db(scraped, [], TODAY, activity_feed=activity)
        assert len(merged) == 1
        assert merged[0]["username"] == "jdoe"


# ---------------------------------------------------------------------------
# STALLED → RE_ENGAGED transition
# ---------------------------------------------------------------------------


class TestStalledReEngaged:
    def test_stalled_member_with_activity_re_engaged(self):
        """STALLED member posts today → RE_ENGAGED"""
        existing = [make_member_record(
            "jdoe", stage="STALLED",
            stalled_since=LAST_WEEK,
            last_activity_date=LAST_WEEK,
        )]
        scraped = [make_scraped_entry("jdoe")]
        activity = [{"username": "jdoe", "last_post_date": TODAY}]

        merged, _, _ = merge_scraped_into_db(scraped, existing, TODAY, activity_feed=activity)
        rec = merged[0]

        assert rec["stage"] == "RE_ENGAGED"
        assert rec["re_engaged_since"] == TODAY
        assert rec["stalled_since"] is None

    def test_stalled_member_without_activity_stays_stalled(self):
        """STALLED member with no recent activity → stays STALLED"""
        existing = [make_member_record(
            "jdoe", stage="STALLED", stalled_since=LAST_WEEK
        )]
        scraped = [make_scraped_entry("jdoe")]

        merged, _, _ = merge_scraped_into_db(scraped, existing, TODAY)
        assert merged[0]["stage"] == "STALLED"

    def test_active_member_not_changed_by_activity(self):
        """ACTIVE member posting → stays ACTIVE (no regression)"""
        existing = [make_member_record("jdoe", stage="ACTIVE")]
        scraped = [make_scraped_entry("jdoe")]
        activity = [{"username": "jdoe", "last_post_date": TODAY}]

        merged, _, _ = merge_scraped_into_db(scraped, existing, TODAY, activity_feed=activity)
        assert merged[0]["stage"] == "ACTIVE"


# ---------------------------------------------------------------------------
# Multi-member scenarios
# ---------------------------------------------------------------------------


class TestMultiMember:
    def test_large_mixed_run(self):
        """Full realistic run: existing + new + churned + activity."""
        existing = [
            make_member_record("alice", stage="ACTIVE", last_activity_date=YESTERDAY),
            make_member_record("bob", stage="INDOCTRINATING", drip_day=3),
            make_member_record("charlie", stage="STALLED", stalled_since=LAST_WEEK,
                               last_activity_date=LAST_WEEK),
            make_member_record("dave"),  # Will churn
        ]
        scraped = [
            make_scraped_entry("alice"),
            make_scraped_entry("bob"),
            make_scraped_entry("charlie"),
            make_scraped_entry("newguy", join_date=TODAY),
            # dave is absent → churn
        ]
        activity = [
            {"username": "alice", "last_post_date": TODAY},
            {"username": "charlie", "last_post_date": TODAY},   # Re-engage
        ]

        merged, new_users, churned = merge_scraped_into_db(
            scraped, existing, TODAY, activity_feed=activity
        )

        by_name = {m["username"]: m for m in merged}

        # alice: ACTIVE, activity updated
        assert by_name["alice"]["stage"] == "ACTIVE"
        assert by_name["alice"]["last_activity_date"] == TODAY

        # bob: INDOCTRINATING, drip_day preserved
        assert by_name["bob"]["stage"] == "INDOCTRINATING"
        assert by_name["bob"]["drip_day"] == 3

        # charlie: STALLED → RE_ENGAGED
        assert by_name["charlie"]["stage"] == "RE_ENGAGED"

        # newguy: NEW_MEMBER
        assert by_name["newguy"]["stage"] == "NEW_MEMBER"
        assert "newguy" in new_users

        # dave: CHURNED
        assert by_name["dave"]["stage"] == "CHURNED"
        assert "dave" in churned

        assert len(merged) == 5   # alice + bob + charlie + newguy + dave


# ---------------------------------------------------------------------------
# detect_stalled_members helper
# ---------------------------------------------------------------------------


class TestDetectStalled:
    def test_active_member_stalled(self):
        members = [
            make_member_record("jdoe", stage="ACTIVE", last_activity_date="2026-05-01"),
        ]
        # TODAY = 2026-05-08 → 7 days > threshold 2 → stalled
        stalled = detect_stalled_members(members, TODAY, stall_threshold_days=2)
        assert "jdoe" in stalled

    def test_active_member_recent_activity_not_stalled(self):
        members = [
            make_member_record("jdoe", stage="ACTIVE", last_activity_date=YESTERDAY),
        ]
        stalled = detect_stalled_members(members, TODAY, stall_threshold_days=2)
        assert "jdoe" not in stalled

    def test_indoctrinating_member_not_checked(self):
        """INDOCTRINATING members are not subject to stall detection."""
        members = [
            make_member_record("jdoe", stage="INDOCTRINATING", last_activity_date=MONTH_AGO),
        ]
        stalled = detect_stalled_members(members, TODAY, stall_threshold_days=2)
        assert "jdoe" not in stalled

    def test_no_activity_date_not_stalled(self):
        """Members with no last_activity_date are not stalled."""
        members = [make_member_record("jdoe", stage="ACTIVE", last_activity_date=None)]
        stalled = detect_stalled_members(members, TODAY, stall_threshold_days=2)
        assert "jdoe" not in stalled


# ---------------------------------------------------------------------------
# detect_intake_call_attendees helper
# ---------------------------------------------------------------------------


class TestIntakeCallDetection:
    def test_display_name_match(self):
        members = [make_member_record("jdoe")]
        members[0]["display_name"] = "John Doe"
        notes = "Great call today. John Doe and Jane Smith both attended."

        attended = detect_intake_call_attendees(members, notes)
        assert "jdoe" in attended

    def test_username_match(self):
        members = [make_member_record("jdoe")]
        members[0]["display_name"] = "SomeOtherName"
        notes = "jdoe showed up and asked great questions."

        attended = detect_intake_call_attendees(members, notes)
        assert "jdoe" in attended

    def test_already_attended_skipped(self):
        members = [make_member_record("jdoe", intake_call_attended=True)]
        members[0]["display_name"] = "John Doe"
        notes = "John Doe was on the call."

        attended = detect_intake_call_attendees(members, notes)
        assert "jdoe" not in attended   # Already marked, not re-added

    def test_partial_name_no_match(self):
        """Substring without word boundary should not match."""
        members = [make_member_record("jo")]
        members[0]["display_name"] = "Jo"
        notes = "John and Josie attended."

        # "Jo" is NOT a whole word in "John" or "Josie"
        # But "Jo" IS standalone as a name... the regex matches \bJo\b
        # In "John", Jo is followed by h — not a word boundary — no match
        # In "Josie", Jo followed by s — no match
        attended = detect_intake_call_attendees(members, notes)
        assert "jo" not in attended

    def test_case_insensitive_match(self):
        members = [make_member_record("jdoe")]
        members[0]["display_name"] = "John Doe"
        notes = "JOHN DOE confirmed attendance."

        attended = detect_intake_call_attendees(members, notes)
        assert "jdoe" in attended

    def test_no_mention_not_attended(self):
        members = [make_member_record("jdoe")]
        members[0]["display_name"] = "John Doe"
        notes = "Alice and Bob showed up today."

        attended = detect_intake_call_attendees(members, notes)
        assert "jdoe" not in attended
