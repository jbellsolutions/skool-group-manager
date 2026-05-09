"""
browser/playbooks/comment_on_post.py — Leave a comment on a Skool post.

NOTE: Comments do NOT count against the DM cap (public engagement, not private DM).

Steps:
  1. Check auth failure halt
  2. Navigate to the post URL
  3. Find the comment input
  4. Type comment text
  5. Submit
  6. Verify comment appeared

Context keys:
    group_url: str
    slack_webhook_url: str
    aggressive: bool
    post_url: str — URL of the post to comment on
    comment_text: str — comment content

Returns:
    status: "success" | "failed" | "captcha" | "auth_failed"
    error: str | None
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

logger = logging.getLogger(__name__)


async def run(context: dict[str, Any]) -> dict[str, Any]:
    """Leave a comment on a Skool post.

    NOTE: Does NOT count against daily DM cap.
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
    comment_text: str = context.get("comment_text", "")

    if not post_url or not comment_text:
        return {"status": "failed", "error": "post_url and comment_text are required"}

    if await check_auth_failures_and_halt(slack_webhook_url):
        return {"status": "auth_failed", "error": "Auth failure threshold reached"}

    session = PlaywrightSession(aggressive=aggressive)
    await session.start()

    try:
        page = await session.new_page()

        logged_in = await ensure_logged_in(page, group_url, slack_webhook_url)
        if not logged_in:
            return {"status": "auth_failed", "error": "Failed to log in"}

        # Navigate to post
        logger.info("Navigating to post: %s", post_url)
        await page.goto(post_url, wait_until="domcontentloaded", timeout=30000)
        await session.human_delay(2.0, 3.5)

        if await check_for_captcha(page):
            return {"status": "captcha", "error": "CAPTCHA on post page"}

        if "login" in page.url.lower():
            return {"status": "auth_failed", "error": "Redirected to login on post page"}

        # Find comment input
        comment_input_selector = (
            "textarea[placeholder*='comment' i], "
            "div[contenteditable='true'][placeholder*='comment' i], "
            "div[contenteditable='true'][data-placeholder*='comment' i], "
            "[data-testid='comment-input'], "
            ".comment-input, "
            "[class*='commentInput']"
        )

        # Sometimes comment input requires clicking "Add a comment..."
        trigger_btn = await page.query_selector(
            "button:has-text('Comment'), "
            "[placeholder*='Add a comment' i], "
            "div:has-text('Add a comment')"
        )
        if trigger_btn:
            await trigger_btn.click()
            await session.human_delay(0.5, 1.0)

        try:
            await page.wait_for_selector(comment_input_selector, timeout=8000)
        except Exception:
            return {"status": "failed", "error": "Comment input not found on post page"}

        comment_input = await page.query_selector(comment_input_selector)
        if not comment_input:
            return {"status": "failed", "error": "Comment input element not found after wait"}

        await comment_input.click()
        await session.human_delay(0.3, 0.6)

        # Type comment
        tag = await comment_input.evaluate("el => el.tagName.toLowerCase()")
        if tag == "textarea":
            await comment_input.fill(comment_text)
        else:
            await page.keyboard.type(comment_text, delay=25 if not aggressive else 0)

        await session.human_delay(0.8, 1.5)

        # Submit comment
        submit_btn = await page.query_selector(
            "button[type='submit']:has-text('Post'), "
            "button:has-text('Post comment'), "
            "button:has-text('Reply'), "
            "[data-testid='submit-comment'], "
            "button[aria-label*='post comment' i]"
        )
        if submit_btn:
            await submit_btn.click()
        else:
            await page.keyboard.press("Control+Return")

        await session.human_delay(1.5, 3.0)

        # Verify comment appeared
        verified = await _verify_comment_appeared(page, comment_text)
        if not verified:
            logger.warning("Could not verify comment was posted")
            return {
                "status": "failed",
                "error": "Could not verify comment appeared on post",
            }

        logger.info("Comment posted on %s", post_url)
        return {"status": "success", "error": None}

    except Exception as e:
        logger.exception("comment_on_post playbook raised: %s", e)
        return {"status": "failed", "error": str(e)}

    finally:
        await session.stop()


async def _verify_comment_appeared(page: Any, comment_text: str) -> bool:
    """Check if the comment text appears in the post's comment section."""
    await asyncio.sleep(1.0)

    comment_check = comment_text[:40].lower()
    comment_els = await page.query_selector_all(
        ".comment, [data-testid='comment'], [class*='commentItem'], [class*='comment-item']"
    )
    for el in comment_els[-10:]:  # Check last 10 (most recently added)
        try:
            text = await el.inner_text()
            if comment_check in text.lower():
                return True
        except Exception:
            continue

    # Fallback: check if input is cleared (submitted)
    input_el = await page.query_selector(
        "textarea[placeholder*='comment' i], div[contenteditable='true']"
    )
    if input_el:
        content = (await input_el.input_value() if await input_el.evaluate(
            "el => el.tagName.toLowerCase()"
        ) == "textarea" else await input_el.inner_text()).strip()
        if not content:
            return True  # Cleared — likely submitted

    return False
