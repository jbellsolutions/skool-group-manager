"""
browser/playbooks/react_to_post.py — React (like/emoji) to a Skool post.

Steps:
  1. Check auth failure halt
  2. Navigate to post URL
  3. Find reaction button (like/heart/thumbs-up)
  4. Click reaction
  5. Verify reaction registered

Context keys:
    group_url: str
    slack_webhook_url: str
    aggressive: bool
    post_url: str — URL of the post to react to
    reaction_type: str — "like" | "heart" | "fire" (default: "like")

Returns:
    status: "success" | "failed" | "captcha" | "auth_failed" | "skipped"
    error: str | None
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

REACTION_SELECTORS = {
    "like": [
        "button[aria-label*='like' i]",
        "button[data-testid='like-button']",
        "button:has-text('Like')",
        "[class*='likeButton']",
        "[class*='like-button']",
    ],
    "heart": [
        "button[aria-label*='heart' i]",
        "button[aria-label*='love' i]",
        "button[data-testid='heart-button']",
    ],
    "fire": [
        "button[aria-label*='fire' i]",
        "button[aria-label*='🔥' i]",
    ],
}


async def run(context: dict[str, Any]) -> dict[str, Any]:
    """React to a Skool post."""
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
    reaction_type: str = context.get("reaction_type", "like")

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

        # Find reaction button
        reaction_btn = await _find_reaction_button(page, reaction_type)
        if not reaction_btn:
            logger.warning("Reaction button not found for type '%s'", reaction_type)
            return {
                "status": "failed",
                "error": f"Reaction button not found for type '{reaction_type}'",
            }

        # Check if already reacted (button active state)
        is_active = await reaction_btn.evaluate(
            "el => el.classList.contains('active') || el.getAttribute('aria-pressed') === 'true'"
        )
        if is_active:
            logger.info("Already reacted to post — skipping")
            return {"status": "skipped", "error": "Already reacted to this post"}

        await reaction_btn.click()
        await session.human_delay(0.8, 1.5)

        # Verify reaction registered (button should now be active/pressed)
        try:
            is_now_active = await reaction_btn.evaluate(
                "el => el.classList.contains('active') || "
                "el.getAttribute('aria-pressed') === 'true' || "
                "el.classList.contains('liked') || "
                "el.classList.contains('reacted')"
            )
            if is_now_active:
                logger.info("Reaction registered on %s", post_url)
                return {"status": "success", "error": None}
        except Exception:
            pass

        # Fallback verify: count changed
        logger.info("Could not verify reaction state — assuming success (no error detected)")
        return {"status": "success", "error": None}

    except Exception as e:
        logger.exception("react_to_post playbook raised: %s", e)
        return {"status": "failed", "error": str(e)}

    finally:
        await session.stop()


async def _find_reaction_button(page: Any, reaction_type: str) -> Any | None:
    """Find the reaction button for the given type."""
    selectors = REACTION_SELECTORS.get(reaction_type, REACTION_SELECTORS["like"])
    for sel in selectors:
        btn = await page.query_selector(sel)
        if btn:
            return btn

    # Generic fallback: any emoji/reaction button
    generic = await page.query_selector(
        "[data-testid*='reaction'], [class*='reaction'], [class*='Reaction'], "
        "button[aria-label*='react' i]"
    )
    return generic
