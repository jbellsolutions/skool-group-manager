#!/usr/bin/env python3
"""
scripts/seed_vault.py — Initialize vault directory structure and empty data files.

Run this before the first deploy to create the vault scaffold.
Also safe to run on an existing vault — won't overwrite existing data.

Usage:
    python scripts/seed_vault.py [config_path]
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))


def main() -> int:
    config_path = sys.argv[1] if len(sys.argv) > 1 else "config.yaml"

    try:
        from skool_manager.config import load_config
        config = load_config(config_path)
    except Exception as e:
        print(f"ERROR: failed to load config — {e}")
        return 1

    slug = config.group.slug
    root = Path(".")

    # Create vault directory structure
    dirs = [
        root / "vault" / "data",
        root / "vault" / "runs",
        root / "vault" / "secrets",
        root / "vault" / "projects",
        root / "vault" / "skills" / "active" / "skool-group-manager" / "drip",
    ]

    print(f"Seeding vault for group: {config.group.name} ({slug})\n")

    for d in dirs:
        d.mkdir(parents=True, exist_ok=True)
        print(f"  ✓ {d}")

    # Create members.md if it doesn't exist
    members_path = Path(config.vault.member_log_path)
    if not members_path.exists():
        members_path.parent.mkdir(parents=True, exist_ok=True)
        members_path.write_text(
            f"# {slug}-members.md\n"
            f"# Writer: scrape-agent (07:45, merge) + eod-agent (18:00, bucket-update apply)\n"
            f"# Readers: engagement-agent, jap-agent, recruiting-agent, eod-agent\n"
            f"# Rule: no other agent writes directly here. All staging goes to bucket-updates.md.\n\n"
            f"members: []\n"
        )
        print(f"\n  ✓ Created {members_path} (empty members DB)")
    else:
        print(f"\n  · {members_path} already exists — skipping")

    # Create content-history.md if it doesn't exist
    content_path = Path(config.vault.content_log_path)
    if not content_path.exists():
        content_path.parent.mkdir(parents=True, exist_ok=True)
        content_path.write_text(
            f"# {slug}-content-history.md\n"
            f"# Writer: content-agent\n"
            f"# Readers: content-agent (dedup guard — last 10 titles)\n\n"
            f"posts: []\n"
        )
        print(f"  ✓ Created {content_path} (empty content history)")
    else:
        print(f"  · {content_path} already exists — skipping")

    # Create welcome DM template stub if it doesn't exist
    welcome_path = Path(config.recruiting.welcome_dm_template)
    if not welcome_path.exists():
        welcome_path.parent.mkdir(parents=True, exist_ok=True)
        welcome_path.write_text(
            f"# Welcome DM Template\n"
            f"# Used by: engagement-agent (welcome DM for new members)\n"
            f"# Voice: {config.content.tone}\n\n"
            f"Hey {{{{display_name}}}}! Welcome to {config.group.name}.\n\n"
            f"[Edit this template with your actual welcome message.]\n\n"
            f"-- {config.operator.brand_name}\n"
        )
        print(f"  ✓ Created {welcome_path} (welcome DM stub)")
    else:
        print(f"  · {welcome_path} already exists — skipping")

    # Create drip Day 1 stub
    drip_path = Path(config.engagement.drip_templates_path) / "day-1.md"
    if not drip_path.exists():
        drip_path.parent.mkdir(parents=True, exist_ok=True)
        drip_path.write_text(
            f"# Drip Day 1 Template\n"
            f"# Used by: engagement-agent (day 1 of indoctrination sequence)\n"
            f"# Voice: {config.content.tone}\n\n"
            f"Hey {{{{display_name}}}}!\n\n"
            f"[Edit this template with your Day 1 drip message.]\n\n"
            f"-- {config.operator.brand_name}\n"
        )
        print(f"  ✓ Created {drip_path} (drip day 1 stub)")
    else:
        print(f"  · {drip_path} already exists — skipping")

    print(f"\nVault seeded. Next: set env vars in .env and run python scripts/test_browser.py\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
