"""
vault/reader.py — Read run files and member database from vault.

All vault reads go through this module. Vault files are YAML-in-Markdown:
  - members.md: YAML under a `members:` key
  - run files: Markdown with embedded YAML blocks
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path
from typing import Any

import yaml

from skool_manager.models import Member


# ---------------------------------------------------------------------------
# Run files
# ---------------------------------------------------------------------------


def run_dir(run_date: str | date | None = None) -> Path:
    """Return the vault/runs/<date>/ directory path."""
    d = run_date or date.today()
    if isinstance(d, date):
        d = d.isoformat()
    return Path("vault/runs") / d


def read_run_file(agent: str, run_date: str | date | None = None) -> str:
    """Read a run output file. Returns empty string if not found."""
    path = run_dir(run_date) / f"{agent}.md"
    if not path.exists():
        return ""
    return path.read_text()


def read_call_notes(run_date: str | date | None = None) -> str:
    """Read call-notes.md for a given date."""
    path = run_dir(run_date) / "call-notes.md"
    if not path.exists():
        return ""
    return path.read_text()


def read_member_activity(run_date: str | date | None = None) -> str:
    """Read member-activity.md for a given date."""
    path = run_dir(run_date) / "member-activity.md"
    if not path.exists():
        return ""
    return path.read_text()


def read_dm_sent(run_date: str | date | None = None) -> set[str]:
    """Return set of usernames DM'd today (intra-day dedup guard)."""
    path = run_dir(run_date) / "dm-sent.txt"
    if not path.exists():
        return set()
    return set(path.read_text().splitlines())


def read_bucket_updates(run_date: str | date | None = None) -> list[dict[str, Any]]:
    """Read staged bucket-updates.md for a given date."""
    path = run_dir(run_date) / "bucket-updates.md"
    if not path.exists():
        return []
    text = path.read_text()
    # Extract YAML block
    try:
        parsed = yaml.safe_load(text)
        if isinstance(parsed, dict) and "updates" in parsed:
            return parsed["updates"] or []
    except yaml.YAMLError:
        pass
    return []


# ---------------------------------------------------------------------------
# Members database
# ---------------------------------------------------------------------------


def load_members_db(member_log_path: str) -> list[Member]:
    """Load members from the persistent YAML member log.

    File format: YAML with a top-level `members:` list.
    Returns empty list if file doesn't exist.
    """
    path = Path(member_log_path)
    if not path.exists():
        return []
    try:
        parsed = yaml.safe_load(path.read_text())
        if not isinstance(parsed, dict):
            return []
        raw_members = parsed.get("members", []) or []
        return [Member.from_dict(m) for m in raw_members]
    except (yaml.YAMLError, KeyError, TypeError):
        return []


# ---------------------------------------------------------------------------
# Content history
# ---------------------------------------------------------------------------


def load_content_history(content_log_path: str, limit: int = 10) -> list[str]:
    """Return last N post titles/topics from content history.

    Looks for lines starting with 'title:' or 'topic:' in the history file.
    """
    path = Path(content_log_path)
    if not path.exists():
        return []
    text = path.read_text()
    items: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        for prefix in ("title:", "topic:", "post_topic:"):
            if stripped.lower().startswith(prefix):
                items.append(stripped[len(prefix):].strip())
    return items[-limit:]


# ---------------------------------------------------------------------------
# Auth failure counter
# ---------------------------------------------------------------------------


def read_auth_failure_count() -> int:
    """Read consecutive auth failure counter from vault."""
    path = Path("vault/runs") / "auth-failures.txt"
    if not path.exists():
        return 0
    try:
        return int(path.read_text().strip())
    except ValueError:
        return 0
