#!/usr/bin/env python3
"""
scripts/validate_config.py — Validate config.yaml before deploying.

Usage:
    python scripts/validate_config.py [config_path]
    python scripts/validate_config.py examples/ai-integrators/config.yaml

Exits 0 if valid, 1 if errors found.
"""

from __future__ import annotations

import sys
from pathlib import Path

# Add src to path for standalone execution
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))


def main() -> int:
    config_path = sys.argv[1] if len(sys.argv) > 1 else "config.yaml"

    if not Path(config_path).exists():
        print(f"ERROR: config file not found: {config_path}")
        return 1

    try:
        from skool_manager.config import load_config, validate_config
    except ImportError as e:
        print(f"ERROR: import failed — {e}")
        print("Make sure you're running from the project root with `uv run`")
        return 1

    print(f"Validating {config_path}...")

    try:
        config = load_config(config_path)
    except Exception as e:
        print(f"ERROR: failed to load config — {e}")
        return 1

    errors = validate_config(config)

    if errors:
        print(f"\nConfig validation FAILED — {len(errors)} error(s):\n")
        for err in errors:
            print(f"  ✗ {err}")
        print()
        return 1

    # Print summary
    print(f"\nConfig valid!\n")
    print(f"  Group:    {config.group.name} ({config.group.slug})")
    print(f"  URL:      {config.group.skool_url}")
    print(f"  Timezone: {config.schedule.timezone}")
    print(f"  Weekdays only: {config.schedule.weekdays_only}")
    print(f"  DM cap:   {config.recruiting.daily_outreach_target}/day")
    print(f"  Drip:     {config.engagement.drip_sequence_days} days")
    print(f"  Stall threshold: {config.jap.stall_threshold_days} days")
    print(f"\nFeatures:")
    for attr, val in vars(config.features).items():
        marker = "✓" if val else "·"
        print(f"  {marker} {attr}: {val}")
    print()

    # Check for placeholder values
    warnings = []
    if "your" in (config.group.skool_url or "").lower():
        warnings.append("group.skool_url looks like a placeholder")
    if not config.operator.slack_webhook_url:
        warnings.append("operator.slack_webhook_url is empty — EOD reports will log-only")

    resource_links = getattr(config.resources, "links", None) or []
    for link in resource_links:
        url = link.url if hasattr(link, "url") else link.get("url", "")
        if "your" in url.lower() or "..." in url:
            warnings.append(f"resources.links contains placeholder URL: {url}")

    if warnings:
        print(f"Warnings ({len(warnings)}):")
        for w in warnings:
            print(f"  ⚠ {w}")
        print()

    return 0


if __name__ == "__main__":
    sys.exit(main())
