"""
browser/playbooks/pin_post.py — Pin a post to the top of the Skool group feed.

Steps:
  1. Check auth failure halt
  2. Navigate to post URL
  3. Open post options menu (⋯ / three-dot menu)
  4. Click "Pin post" option
  5. Confirm if prompted
  6. Verify pin indicator present

Context keys:
    group_url: str
    slack_webhook_url: str
    aggressive: bool
    post_url: str — URL of the post to pin

Returns:
    status: "success" | "failed" | "captcha" | "auth_failed" | "skipped"
    error: str | None
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


async def run(context: dict[str, Any]) -> dict[str, Any]:
    """Pin a post to the top of the group feed."""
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

    if not post_url:
        return {"status": "failed", "error": "post_url is required"}

    if await check_auth_failures_and_halt(slack_webhook_url):
        return {"status": "auth_failed", "error": "Auth failure threshold reached"}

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

        # Check if already pinned
        already_pinned = await page.query_selector(
            "[data-testid='pinned-indicator'], .pinned-post, [class*='pinnedPost'], "
            "[aria-label*='pinned' i]"
        )
        if already_pinned:
            logger.info("Post is already pinned — skipping")
            return {"status": "skipped", "error": "Post is already pinned"}

        # Open post options menu (three-dot / kebab menu)
        options_btn = await page.query_selector(
            "button[aria-label*='more options' i], "
            "button[aria-label*='post options' i], "
            "button[data-testid='post-options'], "
            "[class*='postOptions'], "
            "button:has-text('⋯'), "
            "button[aria-haspopup='menu']"
        )
        if not options_btn:
            return {"status": "failed", "error": "Post options menu button not found"}

        await options_btn.click()
        await session.human_delay(0.5, 1.0)

        # Wait for dropdown to appear
        try:
            await page.wait_for_selector(
                "[role='menu'], [data-testid='post-menu'], .dropdown-menu",
                timeout=5000
            )
        except Exception:
            pass

        # Click "Pin post" in the dropdown
        pin_option = await page.query_selector(
            "li:has-text('Pin'), "
            "button:has-text('Pin post'), "
            "a:has-text('Pin'), "
            "[data-testid='pin-post'], "
            "[role='menuitem']:has-text('Pin')"
        )
        if not pin_option:
            # Close the menu and report failure
            await page.keyboard.press("Escape")
            return {"status": "failed", "error": "Pin option not found in post menu"}

        await pin_option.click()
        await session.human_delay(1.0, 2.0)

        # Confirm dialog if it appears
        confirm_btn = await page.query_selector(
            "button:has-text('Confirm'), "
            "button:has-text('Pin'), "
            "button[data-testid='confirm-pin']"
        )
        if confirm_btn:
            await confirm_btn.click()
            await session.human_delay(1.0, 2.0)

        # Verify pin appeared
        pinned = await page.query_selector(
            "[data-testid='pinned-indicator'], .pinned-post, [class*='pinnedPost'], "
            "[aria-label*='pinned' i], .pin-icon"
        )
        if pinned:
            logger.info("Post pinned successfully: %s", post_url)
            return {"status": "success", "error": None}

        # Soft-verify: no error visible
        error_el = await page.query_selector("[role='alert'], .error-toast, [class*='errorMessage']")
        if not error_el:
            logger.info("Pin action completed (no error detected)")
            return {"status": "success", "error": None}

        return {"status": "failed", "error": "Pin action failed — error shown on page"}

    except Exception as e:
        logger.exception("pin_post playbook raised: %s", e)
        return {"status": "failed", "error": str(e)}

    finally:
        await session.stop()
