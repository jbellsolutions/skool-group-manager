"""
vault/writer.py — Write run files and member database to vault.

All vault writes go through this module. Vault files are YAML-in-Markdown:
  - members.md: YAML under a `members:` key
  - run files: Markdown with embedded YAML blocks
  - dm-sent.txt: one username per line (intra-day dedup, append-only)
  - bucket-updates.md: staged updates applied by eod-agent
  - auth-failures.txt: consecutive auth failure counter
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import yaml

from skool_manager.models import BucketUpdate, Member
from skool_manager.vault.reader import run_dir


# ---------------------------------------------------------------------------
# Run files
# ---------------------------------------------------------------------------


def _ensure_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


def write_run_file(agent: str, text: str, run_date: str | date | None = None) -> Path:
    """Write a run output file. Returns the path written."""
    d = run_dir(run_date)
    _ensure_dir(d)
    path = d / f"{agent}.md"
    path.write_text(text)
    return path


def write_call_notes(text: str, run_date: str | date | None = None) -> Path:
    """Write call-notes.md for a given date."""
    d = run_dir(run_date)
    _ensure_dir(d)
    path = d / "call-notes.md"
    path.write_text(text)
    return path


def write_member_activity(text: str, run_date: str | date | None = None) -> Path:
    """Write member-activity.md for a given date."""
    d = run_dir(run_date)
    _ensure_dir(d)
    path = d / "member-activity.md"
    path.write_text(text)
    return path


def mark_dm_sent_file(username: str, run_date: str | date | None = None) -> None:
    """Append username to dm-sent.txt (file-level write — no async lock).

    Callers inside async context must use tools/dm_counter.py which wraps this
    behind an asyncio.Lock. This function is the raw file write primitive.
    """
    d = run_dir(run_date)
    _ensure_dir(d)
    path = d / "dm-sent.txt"
    with path.open("a") as f:
        f.write(username + "\n")


def write_bucket_updates(
    updates: list[BucketUpdate | dict[str, Any]],
    run_date: str | date | None = None,
) -> Path:
    """Write staged bucket-updates.md for a given date.

    Replaces any existing file — always writes the full list.
    """
    d = run_dir(run_date)
    _ensure_dir(d)
    path = d / "bucket-updates.md"
    raw_updates = []
    for u in updates:
        if isinstance(u, BucketUpdate):
            raw_updates.append(u.to_dict())
        else:
            raw_updates.append(u)
    content = yaml.dump({"updates": raw_updates}, default_flow_style=False, sort_keys=False)
    path.write_text(content)
    return path


def append_bucket_update(
    update: BucketUpdate | dict[str, Any],
    run_date: str | date | None = None,
) -> None:
    """Append a single bucket update to bucket-updates.md.

    Reads existing file, appends entry, writes back. Not concurrent-safe
    (eod-agent is the only writer after morning agents finish).
    """
    from skool_manager.vault.reader import read_bucket_updates

    existing = read_bucket_updates(run_date)
    if isinstance(update, BucketUpdate):
        existing.append(update.to_dict())
    else:
        existing.append(update)
    write_bucket_updates_raw(existing, run_date)


def write_bucket_updates_raw(
    updates: list[dict[str, Any]],
    run_date: str | date | None = None,
) -> Path:
    """Write raw dicts as bucket-updates.md."""
    d = run_dir(run_date)
    _ensure_dir(d)
    path = d / "bucket-updates.md"
    content = yaml.dump({"updates": updates}, default_flow_style=False, sort_keys=False)
    path.write_text(content)
    return path


# ---------------------------------------------------------------------------
# Members database
# ---------------------------------------------------------------------------


def write_members_db(members: list[Member], member_log_path: str) -> Path:
    """Write the full members list to the persistent YAML member log.

    Atomic: writes to .tmp then renames to avoid partial-write corruption.
    File format: YAML with a top-level `members:` list.
    """
    path = Path(member_log_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = [m.to_dict() if isinstance(m, Member) else m for m in members]
    content = yaml.dump({"members": raw}, default_flow_style=False, sort_keys=False)
    # Atomic write via temp file
    tmp = path.with_suffix(".tmp")
    tmp.write_text(content)
    tmp.replace(path)
    return path


def write_members_db_raw(members: list[dict[str, Any]], member_log_path: str) -> Path:
    """Write raw dicts to the persistent YAML member log."""
    path = Path(member_log_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    content = yaml.dump({"members": members}, default_flow_style=False, sort_keys=False)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(content)
    tmp.replace(path)
    return path


# ---------------------------------------------------------------------------
# Content history
# ---------------------------------------------------------------------------


def append_content_history(
    title: str,
    content_log_path: str,
    post_date: str | None = None,
) -> None:
    """Append a post title to the content history log."""
    path = Path(content_log_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    d = post_date or date.today().isoformat()
    with path.open("a") as f:
        f.write(f"\n- date: {d}\n  title: {title}\n")


# ---------------------------------------------------------------------------
# Auth failure counter
# ---------------------------------------------------------------------------


def write_auth_failure_count(count: int) -> None:
    """Write consecutive auth failure counter to vault."""
    path = Path("vault/runs") / "auth-failures.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(str(count))


def increment_auth_failure_count() -> int:
    """Increment and return the auth failure count."""
    from skool_manager.vault.reader import read_auth_failure_count

    count = read_auth_failure_count() + 1
    write_auth_failure_count(count)
    return count


def reset_auth_failure_count() -> None:
    """Reset auth failure counter to zero (call after successful auth)."""
    write_auth_failure_count(0)
