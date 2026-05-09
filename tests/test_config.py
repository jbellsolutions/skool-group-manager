"""
tests/test_config.py — Tests for config loading and validation.
"""

from __future__ import annotations

import pytest
import yaml
import tempfile
import os
from pathlib import Path


def _write_config(tmp_path: Path, overrides: dict | None = None) -> str:
    """Write a minimal valid config.yaml to tmp_path and return the path."""
    base = {
        "group": {
            "name": "Test Group",
            "slug": "test-group",
            "skool_url": "https://www.skool.com/test-group",
            "timezone": "America/New_York",
        },
        "operator": {
            "name": "Test Operator",
            "brand_name": "TestBot",
            "slack_webhook_url": "",
        },
        "content": {
            "tone": "direct, clear",
            "post_topics": ["topic 1", "topic 2"],
        },
        "recruiting": {
            "daily_outreach_target": 10,
        },
        "engagement": {
            "drip_sequence_days": 5,
        },
        "jap": {
            "stall_threshold_days": 3,
        },
        "schedule": {
            "timezone": "America/New_York",
            "weekdays_only": False,
        },
        "vault": {
            "member_log_path": "vault/data/test-group-members.md",
            "content_log_path": "vault/data/test-group-content.md",
        },
        "features": {
            "exa_content_research": False,
        },
    }
    if overrides:
        for k, v in overrides.items():
            if isinstance(v, dict) and k in base:
                base[k].update(v)
            else:
                base[k] = v

    config_path = tmp_path / "config.yaml"
    config_path.write_text(yaml.dump(base))
    return str(config_path)


class TestLoadConfig:
    def test_loads_valid_config(self, tmp_path):
        from skool_manager.config import load_config
        path = _write_config(tmp_path)
        config = load_config(path)
        assert config.group.name == "Test Group"
        assert config.group.slug == "test-group"
        assert config.operator.brand_name == "TestBot"

    def test_missing_file_raises(self, tmp_path):
        from skool_manager.config import load_config
        with pytest.raises(Exception):
            load_config(str(tmp_path / "nonexistent.yaml"))

    def test_defaults_applied(self, tmp_path):
        from skool_manager.config import load_config
        path = _write_config(tmp_path)
        config = load_config(path)
        # Check some defaults
        assert config.schedule.weekdays_only is False
        assert config.recruiting.follow_up_days >= 1
        assert config.engagement.follow_up_hours > 0

    def test_env_var_substitution(self, tmp_path, monkeypatch):
        """SLACK_WEBHOOK_URL should be resolved from env if config uses ${VAR} syntax."""
        monkeypatch.setenv("SLACK_WEBHOOK_URL", "https://hooks.slack.com/test")
        path = _write_config(tmp_path, {
            "operator": {
                "name": "Test Operator",
                "brand_name": "TestBot",
                "slack_webhook_url": "${SLACK_WEBHOOK_URL}",
            }
        })
        from skool_manager.config import load_config
        config = load_config(path)
        # Should resolve to the env var value
        assert config.operator.slack_webhook_url == "https://hooks.slack.com/test"

    def test_features_defaults(self, tmp_path):
        from skool_manager.config import load_config
        path = _write_config(tmp_path)
        config = load_config(path)
        assert hasattr(config.features, "resource_health_check")
        assert hasattr(config.features, "indoctrination_drip")
        assert hasattr(config.features, "moderation")


@pytest.fixture()
def env_vars_set(monkeypatch):
    """Set required env vars so validate_config() treats them as present."""
    monkeypatch.setenv("SKOOL_EMAIL", "test@example.com")
    monkeypatch.setenv("SKOOL_PASSWORD", "testpassword")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")


class TestValidateConfig:
    def test_valid_config_no_errors(self, tmp_path, env_vars_set):
        from skool_manager.config import load_config, validate_config
        path = _write_config(tmp_path)
        config = load_config(path)
        errors = validate_config(config)
        assert errors == [], f"Expected no errors, got: {errors}"

    def test_missing_group_url(self, tmp_path, env_vars_set):
        from skool_manager.config import load_config, validate_config
        path = _write_config(tmp_path, {"group": {"name": "Test", "slug": "test", "skool_url": ""}})
        config = load_config(path)
        errors = validate_config(config)
        assert any("skool_url" in e.lower() or "url" in e.lower() for e in errors), \
            f"Expected skool_url error, got: {errors}"

    def test_missing_group_slug(self, tmp_path, env_vars_set):
        from skool_manager.config import load_config, validate_config
        path = _write_config(tmp_path, {"group": {"name": "Test", "slug": "", "skool_url": "https://www.skool.com/test"}})
        config = load_config(path)
        errors = validate_config(config)
        assert any("slug" in e.lower() for e in errors), f"Expected slug error, got: {errors}"

    def test_zero_dm_cap(self, tmp_path, env_vars_set):
        from skool_manager.config import load_config, validate_config
        path = _write_config(tmp_path, {"recruiting": {"daily_outreach_target": 0}})
        config = load_config(path)
        errors = validate_config(config)
        assert any("outreach" in e.lower() or "dm" in e.lower() or "target" in e.lower() for e in errors), \
            f"Expected DM cap error, got: {errors}"

    def test_example_ai_integrators_valid(self, env_vars_set):
        """The AI Integrators example config must pass validation."""
        from skool_manager.config import load_config, validate_config
        example_path = Path("examples/ai-integrators/config.yaml")
        if not example_path.exists():
            pytest.skip("examples/ai-integrators/config.yaml not found")
        config = load_config(str(example_path))
        errors = validate_config(config)
        assert errors == [], f"AI Integrators config has errors: {errors}"

    def test_example_sanders_valid(self, env_vars_set):
        """The Sanders example config must pass validation."""
        from skool_manager.config import load_config, validate_config
        example_path = Path("examples/sanders/config.yaml")
        if not example_path.exists():
            pytest.skip("examples/sanders/config.yaml not found")
        config = load_config(str(example_path))
        errors = validate_config(config)
        assert errors == [], f"Sanders config has errors: {errors}"


class TestScheduleConfig:
    def test_weekdays_only_false_by_default(self, tmp_path):
        from skool_manager.config import load_config
        path = _write_config(tmp_path)
        config = load_config(path)
        assert config.schedule.weekdays_only is False

    def test_weekdays_only_true(self, tmp_path):
        from skool_manager.config import load_config
        path = _write_config(tmp_path, {"schedule": {"timezone": "America/New_York", "weekdays_only": True}})
        config = load_config(path)
        assert config.schedule.weekdays_only is True

    def test_default_cron_entries(self, tmp_path):
        from skool_manager.config import load_config
        path = _write_config(tmp_path)
        config = load_config(path)
        cron = config.schedule.cron
        assert "scrape" in cron
        assert "morning_burst" in cron
        assert "eod_report" in cron
        assert "resources_check" in cron
