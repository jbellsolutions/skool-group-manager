"""
browser/runner.py — Playbook dispatcher.

Maps playbook names to their Python implementation functions.
Each playbook is a Python function that uses Playwright directly.
The YAML files in browser/playbooks/ are documentation-only spec files.

Architecture decision (Gap #4 — Option B):
  Python functions with Playwright. YAML playbooks kept as spec/documentation.
  Each YAML maps 1:1 to a Python function in browser/playbooks/.

Usage (via session.py, not directly):
    from skool_manager.browser.runner import run_playbook
    result = await run_playbook("send-dm", context)

Context dict keys (common):
    group_url: str — Skool group URL from config
    slack_webhook_url: str — for auth failure alerts
    aggressive: bool — skip human delays (dev/test only)
    ... playbook-specific keys
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Playbook registry
# ---------------------------------------------------------------------------

# Populated lazily to avoid import-time Playwright initialization
_REGISTRY: dict[str, Any] = {}


def _get_registry() -> dict[str, Any]:
    global _REGISTRY
    if _REGISTRY:
        return _REGISTRY

    from skool_manager.browser.playbooks.login import run as login_run
    from skool_manager.browser.playbooks.scrape_members import run as scrape_run
    from skool_manager.browser.playbooks.send_dm import run as send_dm_run
    from skool_manager.browser.playbooks.post_to_feed import run as post_run
    from skool_manager.browser.playbooks.comment_on_post import run as comment_run
    from skool_manager.browser.playbooks.react_to_post import run as react_run
    from skool_manager.browser.playbooks.pin_post import run as pin_run
    from skool_manager.browser.playbooks.edit_resource import run as edit_resource_run
    from skool_manager.browser.playbooks.edit_event import run as edit_event_run
    from skool_manager.browser.playbooks.delete_post import run as delete_post_run

    _REGISTRY = {
        "login": login_run,
        "scrape-members": scrape_run,
        "scrape-activity": scrape_run,   # Alias
        "send-dm": send_dm_run,
        "post-to-feed": post_run,
        "comment-on-post": comment_run,
        "react-to-post": react_run,
        "pin-post": pin_run,
        "edit-resource": edit_resource_run,
        "edit-event": edit_event_run,
        "delete-post": delete_post_run,
    }
    return _REGISTRY


async def run_playbook(name: str, context: dict[str, Any]) -> dict[str, Any]:
    """Dispatch to the named playbook implementation.

    Returns a result dict with at minimum:
        status: str — "success", "failed", "captcha", "auth_failed", "skipped"
        error: str | None
    """
    registry = _get_registry()
    fn = registry.get(name)

    if fn is None:
        logger.error("Unknown playbook: %s (available: %s)", name, list(registry.keys()))
        return {
            "status": "failed",
            "error": f"Unknown playbook: {name}",
        }

    try:
        logger.info("Running playbook: %s", name)
        result = await fn(context)
        logger.info("Playbook %s completed: %s", name, result.get("status", "?"))
        return result
    except Exception as e:
        logger.exception("Playbook %s raised an exception: %s", name, e)
        return {
            "status": "failed",
            "error": str(e),
        }
