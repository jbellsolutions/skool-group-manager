"""
tools/dm_counter.py — Async-safe DM deduplication and budget tracking.

The intra-day dedup guard (Gap #1 in architecture plan):
  - dm-sent.txt is the authoritative same-day guard
  - Protected by a module-level asyncio.Lock (Gap #14)
  - All agents read/write through this module — never touch dm-sent.txt directly
  - last_dm_sent_date in members.md is the cross-day persistent guard

asyncio.Lock note (Gap #14): The lock must be created inside a running event loop
on Python 3.10+. We use lazy initialization to handle import-time scenarios
(e.g., test setup before the event loop starts). The lock is initialized on first use.

Usage:
    from skool_manager.tools.dm_counter import is_dm_sent_today, mark_dm_sent

    if not await is_dm_sent_today(username):
        # send DM
        await mark_dm_sent(username)
"""

from __future__ import annotations

import asyncio
from datetime import date
from pathlib import Path

from skool_manager.vault.reader import run_dir


# ---------------------------------------------------------------------------
# Lock singleton (lazy-initialized)
# ---------------------------------------------------------------------------

_DM_SENT_LOCK: asyncio.Lock | None = None


def _get_lock() -> asyncio.Lock:
    """Return the module-level DM lock, creating it if needed.

    Safe to call from within a running event loop (Python 3.10+ compatible).
    """
    global _DM_SENT_LOCK
    if _DM_SENT_LOCK is None:
        _DM_SENT_LOCK = asyncio.Lock()
    return _DM_SENT_LOCK


def initialize_lock() -> None:
    """Explicitly initialize the lock inside the event loop.

    Call this from main.py's lifespan startup to ensure the lock is created
    in the correct event loop context before any agents run.
    """
    global _DM_SENT_LOCK
    _DM_SENT_LOCK = asyncio.Lock()


# ---------------------------------------------------------------------------
# Path helper
# ---------------------------------------------------------------------------


def _dm_sent_path(run_date: str | date | None = None) -> Path:
    d = run_dir(run_date)
    d.mkdir(parents=True, exist_ok=True)
    return d / "dm-sent.txt"


# ---------------------------------------------------------------------------
# Async public API (use these in all async agent code)
# ---------------------------------------------------------------------------


async def is_dm_sent_today(
    username: str,
    run_date: str | date | None = None,
) -> bool:
    """Return True if this username already received a DM today.

    Thread-safe via asyncio.Lock — concurrent agents share the same guard.
    """
    async with _get_lock():
        path = _dm_sent_path(run_date)
        if not path.exists():
            return False
        return username in path.read_text().splitlines()


async def mark_dm_sent(
    username: str,
    run_date: str | date | None = None,
) -> None:
    """Record that a DM was sent to username today.

    Appends to dm-sent.txt under the async lock. Call immediately after
    a successful DM send — before any await yields control to other tasks.
    """
    async with _get_lock():
        path = _dm_sent_path(run_date)
        with path.open("a") as f:
            f.write(username + "\n")


async def get_dm_sent_today(
    run_date: str | date | None = None,
) -> set[str]:
    """Return the set of usernames DM'd today."""
    async with _get_lock():
        path = _dm_sent_path(run_date)
        if not path.exists():
            return set()
        return set(path.read_text().splitlines())


async def get_dm_count_today(run_date: str | date | None = None) -> int:
    """Return count of DMs sent today."""
    sent = await get_dm_sent_today(run_date)
    return len(sent)


async def can_send_dm(
    username: str,
    daily_cap: int,
    run_date: str | date | None = None,
) -> bool:
    """Return True if we can send a DM to username (not already sent + under cap)."""
    async with _get_lock():
        path = _dm_sent_path(run_date)
        if not path.exists():
            sent = set()
        else:
            sent = set(path.read_text().splitlines())

        if username in sent:
            return False   # Already sent today

        if len(sent) >= daily_cap:
            return False   # Cap reached

        return True


# ---------------------------------------------------------------------------
# Sync helpers (for scripts, tests, eod-agent)
# ---------------------------------------------------------------------------


def read_dm_sent_sync(run_date: str | date | None = None) -> set[str]:
    """Synchronous read of dm-sent.txt (no lock — use only in single-threaded context)."""
    path = _dm_sent_path(run_date)
    if not path.exists():
        return set()
    return set(path.read_text().splitlines())


def mark_dm_sent_sync(username: str, run_date: str | date | None = None) -> None:
    """Synchronous write to dm-sent.txt (no lock — use only in single-threaded context)."""
    path = _dm_sent_path(run_date)
    with path.open("a") as f:
        f.write(username + "\n")
