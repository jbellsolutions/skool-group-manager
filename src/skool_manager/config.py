"""
config.py — GroupConfig dataclass, load_config(), validate_config()

Single config.yaml per deployment. One operator, one Skool group.
All sensitive values come from environment variables — never from this file.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


# ---------------------------------------------------------------------------
# Dataclasses
# ---------------------------------------------------------------------------


@dataclass
class GroupConfig:
    name: str
    slug: str
    skool_url: str
    timezone: str = "America/New_York"


@dataclass
class OperatorConfig:
    name: str
    brand_name: str
    slack_webhook_url: str = ""
    slack_channel: str = "#daily-ops"


@dataclass
class ContentConfig:
    tone: str = "direct, action-focused, no fluff"
    post_voice: str = ""
    post_topics: list[str] = field(default_factory=list)
    morning_post_time: str = "08:00"
    afternoon_post_times: list[str] = field(default_factory=lambda: ["14:00", "16:00"])
    ai_news_sources: list[str] = field(default_factory=list)


@dataclass
class RecruitingConfig:
    daily_outreach_target: int = 25
    follow_up_days: int = 2
    warm_lead_sources: list[str] = field(default_factory=list)
    welcome_dm_template: str = "vault/skills/active/skool-group-manager/welcome-dm.md"


@dataclass
class EngagementConfig:
    intake_call_time: str = "daily 10:00"
    intake_call_platform: str = "Zoom"
    follow_up_hours: int = 48
    drip_sequence_days: int = 7
    drip_templates_path: str = "vault/skills/active/skool-group-manager/drip/"


@dataclass
class JapConfig:
    stall_threshold_days: int = 2
    re_engage_threshold_days: int = 14
    kpi_fields: list[str] = field(default_factory=lambda: ["emails_sent", "interviews_booked"])


@dataclass
class ScheduleConfig:
    timezone: str = "America/New_York"
    weekdays_only: bool = False
    cron: dict[str, str] = field(
        default_factory=lambda: {
            "scrape": "45 7 * * *",
            "morning_burst": "0 8 * * *",
            "afternoon_1": "0 14 * * *",
            "afternoon_2": "0 16 * * *",
            "jap_review": "0 17 * * *",
            "eod_report": "0 18 * * *",
            "resources_check": "0 6 * * 1",
        }
    )


@dataclass
class ResourceLink:
    label: str
    url: str


@dataclass
class ResourcesConfig:
    links: list[ResourceLink] = field(default_factory=list)


@dataclass
class VaultConfig:
    member_log_path: str = "vault/data/members.md"
    content_log_path: str = "vault/data/content-history.md"
    run_path: str = "vault/runs/YYYY-MM-DD/"


@dataclass
class NotificationsConfig:
    slack_webhook_env: str = "SLACK_WEBHOOK_URL"
    eod_format: str = "xander-checklist"


@dataclass
class FeaturesConfig:
    comment_engagement: bool = True
    resource_health_check: bool = True
    indoctrination_drip: bool = True
    exa_content_research: bool = False
    moderation: bool = False
    cold_recruiting: bool = True
    aggressive_automation: bool = False
    max_scrape_pages: int = 10


@dataclass
class AppConfig:
    group: GroupConfig
    operator: OperatorConfig
    content: ContentConfig
    recruiting: RecruitingConfig
    engagement: EngagementConfig
    jap: JapConfig
    schedule: ScheduleConfig
    resources: ResourcesConfig
    vault: VaultConfig
    notifications: NotificationsConfig
    features: FeaturesConfig


# ---------------------------------------------------------------------------
# Loader
# ---------------------------------------------------------------------------


def _resolve_env_vars(value: Any) -> Any:
    """Recursively resolve ${VAR_NAME} placeholders from environment."""
    if isinstance(value, str):
        def replacer(match: re.Match) -> str:
            var_name = match.group(1)
            return os.environ.get(var_name, match.group(0))
        return re.sub(r"\$\{([^}]+)\}", replacer, value)
    elif isinstance(value, dict):
        return {k: _resolve_env_vars(v) for k, v in value.items()}
    elif isinstance(value, list):
        return [_resolve_env_vars(item) for item in value]
    return value


def load_config(path: str | Path = "config.yaml") -> AppConfig:
    """Load and parse config.yaml, resolving env-var placeholders."""
    config_path = Path(path)
    if not config_path.exists():
        raise FileNotFoundError(f"Config file not found: {config_path.absolute()}")

    with config_path.open() as f:
        raw = yaml.safe_load(f)

    raw = _resolve_env_vars(raw)

    g = raw.get("group", {})
    group = GroupConfig(
        name=g.get("name", ""),
        slug=g.get("slug", g.get("name", "").lower().replace(" ", "-")),
        skool_url=g.get("skool_url", ""),
        timezone=g.get("timezone", "America/New_York"),
    )

    op = raw.get("operator", {})
    operator = OperatorConfig(
        name=op.get("name", ""),
        brand_name=op.get("brand_name", op.get("name", "")),
        slack_webhook_url=op.get("slack_webhook_url", os.environ.get("SLACK_WEBHOOK_URL", "")),
        slack_channel=op.get("slack_channel", "#daily-ops"),
    )

    ct = raw.get("content", {})
    content = ContentConfig(
        tone=ct.get("tone", "direct, action-focused, no fluff"),
        post_voice=ct.get("post_voice", ""),
        post_topics=ct.get("post_topics", []),
        morning_post_time=ct.get("morning_post_time", "08:00"),
        afternoon_post_times=ct.get("afternoon_post_times", ["14:00", "16:00"]),
        ai_news_sources=ct.get("ai_news_sources", []),
    )

    rec = raw.get("recruiting", {})
    recruiting = RecruitingConfig(
        daily_outreach_target=rec.get("daily_outreach_target", 25),
        follow_up_days=rec.get("follow_up_days", 2),
        warm_lead_sources=rec.get("warm_lead_sources", []),
        welcome_dm_template=rec.get(
            "welcome_dm_template",
            "vault/skills/active/skool-group-manager/welcome-dm.md",
        ),
    )

    eng = raw.get("engagement", {})
    engagement = EngagementConfig(
        intake_call_time=eng.get("intake_call_time", "daily 10:00"),
        intake_call_platform=eng.get("intake_call_platform", "Zoom"),
        follow_up_hours=eng.get("follow_up_hours", 48),
        drip_sequence_days=eng.get("drip_sequence_days", 7),
        drip_templates_path=eng.get(
            "drip_templates_path",
            "vault/skills/active/skool-group-manager/drip/",
        ),
    )

    jap_raw = raw.get("jap", {})
    jap = JapConfig(
        stall_threshold_days=jap_raw.get("stall_threshold_days", 2),
        re_engage_threshold_days=jap_raw.get("re_engage_threshold_days", 14),
        kpi_fields=jap_raw.get("kpi_fields", ["emails_sent", "interviews_booked"]),
    )

    sched_raw = raw.get("schedule", {})
    _default_cron = ScheduleConfig().cron  # use dataclass default_factory via instance
    _raw_cron = sched_raw.get("cron", {})
    # Merge: raw cron keys override defaults; missing keys fall back to defaults
    schedule = ScheduleConfig(
        timezone=sched_raw.get("timezone", "America/New_York"),
        weekdays_only=sched_raw.get("weekdays_only", False),
        cron={**_default_cron, **_raw_cron},
    )

    res_raw = raw.get("resources", {})
    resources = ResourcesConfig(
        links=[ResourceLink(**lnk) for lnk in res_raw.get("links", [])]
    )

    vault_raw = raw.get("vault", {})
    vault = VaultConfig(
        member_log_path=vault_raw.get("member_log_path", f"vault/data/{group.slug}-members.md"),
        content_log_path=vault_raw.get(
            "content_log_path", f"vault/data/{group.slug}-content-history.md"
        ),
        run_path=vault_raw.get("run_path", "vault/runs/YYYY-MM-DD/"),
    )

    notif_raw = raw.get("notifications", {})
    notifications = NotificationsConfig(
        slack_webhook_env=notif_raw.get("slack_webhook_env", "SLACK_WEBHOOK_URL"),
        eod_format=notif_raw.get("eod_format", "xander-checklist"),
    )

    feat_raw = raw.get("features", {})
    features = FeaturesConfig(
        comment_engagement=feat_raw.get("comment_engagement", True),
        resource_health_check=feat_raw.get("resource_health_check", True),
        indoctrination_drip=feat_raw.get("indoctrination_drip", True),
        exa_content_research=feat_raw.get("exa_content_research", False),
        moderation=feat_raw.get("moderation", False),
        cold_recruiting=feat_raw.get("cold_recruiting", True),
        aggressive_automation=feat_raw.get("aggressive_automation", False),
        max_scrape_pages=feat_raw.get("max_scrape_pages", 10),
    )

    return AppConfig(
        group=group,
        operator=operator,
        content=content,
        recruiting=recruiting,
        engagement=engagement,
        jap=jap,
        schedule=schedule,
        resources=resources,
        vault=vault,
        notifications=notifications,
        features=features,
    )


# ---------------------------------------------------------------------------
# Validator
# ---------------------------------------------------------------------------


def validate_config(cfg: AppConfig) -> list[str]:
    """Return a list of validation error strings. Empty list = valid."""
    errors: list[str] = []

    if not cfg.group.name:
        errors.append("group.name is required")
    if not cfg.group.slug:
        errors.append("group.slug is required")
    if not cfg.group.skool_url:
        errors.append("group.skool_url is required")
    elif not cfg.group.skool_url.startswith("https://www.skool.com/"):
        errors.append("group.skool_url must start with https://www.skool.com/")

    if not cfg.operator.name:
        errors.append("operator.name is required")

    if cfg.recruiting.daily_outreach_target < 1:
        errors.append("recruiting.daily_outreach_target must be >= 1")
    if cfg.recruiting.daily_outreach_target > 100:
        errors.append("recruiting.daily_outreach_target must be <= 100 (Skool ToS safety)")

    if cfg.engagement.follow_up_hours < 1:
        errors.append("engagement.follow_up_hours must be >= 1")
    if cfg.engagement.drip_sequence_days < 1:
        errors.append("engagement.drip_sequence_days must be >= 1")

    if cfg.jap.stall_threshold_days < 1:
        errors.append("jap.stall_threshold_days must be >= 1")

    # Warn if SKOOL_EMAIL / SKOOL_PASSWORD missing — not config errors, but runtime will fail
    if not os.environ.get("SKOOL_EMAIL"):
        errors.append("ENV: SKOOL_EMAIL is not set")
    if not os.environ.get("SKOOL_PASSWORD"):
        errors.append("ENV: SKOOL_PASSWORD is not set")
    if not os.environ.get("ANTHROPIC_API_KEY") and not os.environ.get("OPENAI_API_KEY"):
        errors.append("ENV: At least one of ANTHROPIC_API_KEY or OPENAI_API_KEY must be set")

    return errors
