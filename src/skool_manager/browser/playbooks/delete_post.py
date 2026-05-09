"""
browser/playbooks/delete_post.py — Delete a post from the Skool group feed.

FEATURE FLAG: Only enabled when config.features.moderation is True.
This playbook should only be dispatched when moderation is explicitly enabled
and a specific post has been flagged for removal.

Steps:
  1. Check auth failure halt
  2. Navigate to post URL
  3. Open post options menu
  4. Click "Delete post"
  5. Confirm deletion dialog
  6. Verify post is removed

Context keys:
    group_url: str
    slack_webhook_url: str
    aggressive: bool
    post_url: str — URL of the post to delete
    moderation_enabled: bool — must be True (feature flag guard)
    reason: str | None — optional reason for logging

Returns:
    status: "success" | "failed" | "captcha" | "auth_failed" | "skipped"
    error: str | None
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

logger = logging.getLogger(__name__)


async def run(context: dict[str, Any]) -> dict[str, Any]:
    """Delete a Skool group post.

    CONSTRAINT: moderation_enabled must be True in context or this returns 'skipped'.
    """
    from skool_manager.browser.session import (
        PlaywrightSession,
        check_auth_failures_and_halt,
        check_for_captcha,
        ensure_logged_in,
    )

    group_url: str = context.get("group_url", "")
    slack_webhook_url: str = context.get("slack_webhook_url", "")
    aggressive: bool = context.get("aggressive", False)
    post_url: str = context.get("post_url", "")
    moderation_enabled: bool = context.get("moderation_enabled", False)
    reason: str = context.get("reason", "")

    if not post_url:
        return {"status": "failed", "error": "post_url is required"}

    # Feature flag guard — MUST be explicitly enabled
    if not moderation_enabled:
        logger.info("delete-post called but moderation feature is disabled — skipping")
        return {
            "status": "skipped",
            "error": "Moderation feature (features.moderation) is not enabled",
        }

    if await check_auth_failures_and_halt(slack_webhook_url):
        return {"status": "auth_failed", "error": "Auth failure threshold reached"}

    if reason:
        logger.info("Deleting post %s — reason: %s", post_url, reason)
    else:
        logger.info("Deleting post: %s", post_url)

    session = PlaywrightSession(aggressive=aggressive)
    await session.start()

    try:
        page = await session.new_page()

        logged_in = await ensure_logged_in(page, group_url, slack_webhook_url)
        if not logged_in:
            return {"status": "auth_failed", "error": "Failed to log in"}

        logger.info("Navigating to post: %s", post_url)
        await page.goto(post_url, wait_until="domcontentloaded", timeout=30000)
        await session.human_delay(2.0, 3.5)

        if await check_for_captcha(page):
            return {"status": "captcha", "error": "CAPTCHA on post page"}

        if "login" in page.url.lower():
            return {"status": "auth_failed", "error": "Redirected to login"}

        # Verify we're on a post page (not a 404 or error page)
        page_content = await page.content()
        if "page not found" in page_content.lower() or "404" in page.url:
            return {"status": "skipped", "error": "Post not found (may already be deleted)"}

        # Open post options menu
        options_btn = await page.query_selector(
            "button[aria-label*='more options' i], "
            "button[aria-label*='post options' i], "
            "button[data-testid='post-options'], "
            "[class*='postOptions'], "
            "button[aria-haspopup='menu']"
        )
        if not options_btn:
            return {"status": "failed", "error": "Post options menu not found — no admin access?"}

        await options_btn.click()
        await session.human_delay(0.5, 1.0)

        # Wait for dropdown
        try:
            await page.wait_for_selector("[role='menu'], .dropdown-menu", timeout=5000)
        except Exception:
            pass

        # Click Delete option
        delete_option = await page.query_selector(
            "li:has-text('Delete'), "
            "button:has-text('Delete post'), "
            "a:has-text('Delete'), "
            "[data-testid='delete-post'], "
            "[role='menuitem']:has-text('Delete')"
        )
        if not delete_option:
            await page.keyboard.press("Escape")
            return {"status": "failed", "error": "Delete option not found in post menu"}

        await delete_option.click()
        await session.human_delay(0.5, 1.0)

        # Confirm deletion dialog
        confirm_btn = await page.query_selector(
            "button:has-text('Delete'), "
            "button:has-text('Confirm'), "
            "button[data-testid='confirm-delete'], "
            "button[class*='danger']:has-text('Delete')"
        )
        if confirm_btn:
            await confirm_btn.click()
            await session.human_delay(2.0, 3.5)
        else:
            # No confirmation dialog — deletion may be immediate
            await asyncio.sleep(1.0)

        # Verify post is gone — should be redirected away or see "post deleted" message
        current_url = page.url
        success_indicators = [
            group_url.rstrip("/") + "/feed" in current_url,
            group_url.rstrip("/") in current_url and post_url not in current_url,
        ]

        if any(success_indicators):
            logger.info("Post deleted — redirected to: %s", current_url)
            return {"status": "success", "error": None}

        # Check for "post deleted" or "not found" message on current page
        page_text = await page.inner_text("body") if await page.query_selector("body") else ""
        if any(phrase in page_text.lower() for phrase in ["deleted", "not found", "no longer available"]):
            logger.info("Post deleted — deletion confirmed via page content")
            return {"status": "success", "error": None}

        # Check for error
        error_el = await page.query_selector("[role='alert'], .error-toast")
        if error_el:
            error_text = await error_el.inner_text()
            return {"status": "failed", "error": f"Delete error: {error_text.strip()[:200]}"}

        # Soft verify: no longer on the post URL
        if page.url != post_url:
            return {"status": "success", "error": None}

        return {"status": "failed", "error": "Could not verify post was deleted"}

    except Exception as e:
        logger.exception("delete_post playbook raised: %s", e)
        return {"status": "failed", "error": str(e)}

    finally:
        await session.stop()
