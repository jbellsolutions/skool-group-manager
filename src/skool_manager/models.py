"""
models.py — Core data models for the Skool Group Manager.

Member: persistent record in vault/data/<group>-members.md
BucketUpdate: staging entry written by agents, applied atomically by eod-agent
RunStatus: per-agent run outcome
PendingAction: human-intervention requests
DmBudget: priority-queue output for a given run
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any


# ---------------------------------------------------------------------------
# Member lifecycle
# ---------------------------------------------------------------------------


class MemberStage(str, Enum):
    PROSPECT = "PROSPECT"
    NEW_MEMBER = "NEW_MEMBER"
    INDOCTRINATING = "INDOCTRINATING"
    ACTIVE = "ACTIVE"
    STALLED = "STALLED"
    RE_ENGAGED = "RE_ENGAGED"
    GRADUATED = "GRADUATED"
    CHURNED = "CHURNED"


@dataclass
class Member:
    username: str
    display_name: str
    profile_url: str
    skool_join_date: str | None = None          # YYYY-MM-DD, from Skool Members tab
    first_seen_date: str | None = None          # YYYY-MM-DD, date our scrape first detected them
    stage: MemberStage = MemberStage.NEW_MEMBER
    buckets: list[str] = field(default_factory=list)
    drip_day: int = 0                           # current drip sequence day
    drip_started_at: str | None = None          # YYYY-MM-DD
    stalled_since: str | None = None            # YYYY-MM-DD or null
    re_engaged_since: str | None = None         # YYYY-MM-DD or null
    last_activity_date: str | None = None       # YYYY-MM-DD, most recent post/comment
    last_dm_sent_date: str | None = None        # YYYY-MM-DD — cross-day persistent guard
    welcome_dm_sent_at: str | None = None       # ISO datetime — for 48h follow-up timer
    intake_call_attended: bool = False
    custom_kpis: dict[str, Any] = field(default_factory=dict)
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "username": self.username,
            "display_name": self.display_name,
            "profile_url": self.profile_url,
            "skool_join_date": self.skool_join_date,
            "first_seen_date": self.first_seen_date,
            "stage": self.stage.value if isinstance(self.stage, MemberStage) else self.stage,
            "buckets": self.buckets,
            "drip_day": self.drip_day,
            "drip_started_at": self.drip_started_at,
            "stalled_since": self.stalled_since,
            "re_engaged_since": self.re_engaged_since,
            "last_activity_date": self.last_activity_date,
            "last_dm_sent_date": self.last_dm_sent_date,
            "welcome_dm_sent_at": self.welcome_dm_sent_at,
            "intake_call_attended": self.intake_call_attended,
            "custom_kpis": self.custom_kpis,
            "notes": self.notes,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Member":
        stage_val = data.get("stage", "NEW_MEMBER")
        try:
            stage = MemberStage(stage_val)
        except ValueError:
            stage = MemberStage.ACTIVE
        return cls(
            username=data["username"],
            display_name=data.get("display_name", data["username"]),
            profile_url=data.get("profile_url", ""),
            skool_join_date=data.get("skool_join_date"),
            first_seen_date=data.get("first_seen_date"),
            stage=stage,
            buckets=data.get("buckets", []),
            drip_day=data.get("drip_day", 0),
            drip_started_at=data.get("drip_started_at"),
            stalled_since=data.get("stalled_since"),
            re_engaged_since=data.get("re_engaged_since"),
            last_activity_date=data.get("last_activity_date"),
            last_dm_sent_date=data.get("last_dm_sent_date"),
            welcome_dm_sent_at=data.get("welcome_dm_sent_at"),
            intake_call_attended=data.get("intake_call_attended", False),
            custom_kpis=data.get("custom_kpis", {}),
            notes=data.get("notes", ""),
        )


# ---------------------------------------------------------------------------
# Bucket updates (staging pattern)
# ---------------------------------------------------------------------------


class BucketAction(str, Enum):
    SET_STAGE = "set_stage"
    SET_FIELD = "set_field"
    INCREMENT = "increment"
    APPEND_BUCKET = "append_bucket"
    REMOVE_BUCKET = "remove_bucket"


@dataclass
class BucketUpdate:
    username: str
    action: BucketAction
    agent: str
    value: Any = None           # for set_stage
    field: str | None = None    # for set_field, increment
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "username": self.username,
            "action": self.action.value if isinstance(self.action, BucketAction) else self.action,
            "agent": self.agent,
            "reason": self.reason,
        }
        if self.value is not None:
            d["value"] = self.value
        if self.field is not None:
            d["field"] = self.field
        return d

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "BucketUpdate":
        action_val = data.get("action", "set_field")
        try:
            action = BucketAction(action_val)
        except ValueError:
            action = BucketAction.SET_FIELD
        return cls(
            username=data["username"],
            action=action,
            agent=data.get("agent", "unknown"),
            value=data.get("value"),
            field=data.get("field"),
            reason=data.get("reason", ""),
        )


# ---------------------------------------------------------------------------
# Run status
# ---------------------------------------------------------------------------


class RunOutcome(str, Enum):
    SUCCESS = "success"
    PARTIAL = "partial"
    FAILED = "failed"
    SKIPPED = "skipped"


@dataclass
class RunStatus:
    agent: str
    date: str                   # YYYY-MM-DD
    outcome: RunOutcome
    started_at: str | None = None
    finished_at: str | None = None
    details: str = ""
    pending_actions: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "agent": self.agent,
            "date": self.date,
            "outcome": self.outcome.value,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "details": self.details,
            "pending_actions": self.pending_actions,
        }


# ---------------------------------------------------------------------------
# Pending actions (human-intervention requests)
# ---------------------------------------------------------------------------


class PendingActionType(str, Enum):
    CAPTCHA = "captcha"
    LOGIN_REQUIRED = "login_required"
    BROKEN_RESOURCE = "broken_resource"
    MANUAL_REVIEW = "manual_review"
    AUTH_FAILURE_HALT = "auth_failure_halt"


@dataclass
class PendingAction:
    action_type: PendingActionType
    agent: str
    message: str
    created_at: str = field(default_factory=lambda: datetime.utcnow().isoformat() + "Z")
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "action_type": self.action_type.value,
            "agent": self.agent,
            "message": self.message,
            "created_at": self.created_at,
            "metadata": self.metadata,
        }


# ---------------------------------------------------------------------------
# DM budget
# ---------------------------------------------------------------------------


@dataclass
class DmCandidate:
    username: str
    profile_url: str
    priority: int               # 1 = highest, 9 = lowest
    dm_type: str                # welcome, drip, recap, coaching, etc.
    message: str
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class DmBudget:
    date: str
    daily_cap: int
    already_sent_today: int
    remaining: int
    queue: list[DmCandidate] = field(default_factory=list)

    @property
    def can_send(self) -> bool:
        return self.already_sent_today < self.daily_cap
