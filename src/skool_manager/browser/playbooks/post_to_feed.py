"""
browser/playbooks/post_to_feed.py — Post content to the Skool group feed.

Spec: browser/playbooks/post-to-feed.yaml
Steps:
  1. Check auth failure halt
  2. Navigate to group /feed
  3. Click "Write a post" / compose button
  4. Type post content (title + body if provided)
  5. Submit post
  6. Wait for post to appear in feed (verify step)
  7. NEVER retry verify failure (unbreakable constraint)

Context keys:
    group_url: str
    slack_webhook_url: str
    aggressive: bool
    post_title: str — optional post title
    post_body: str — main post content (required)
    post_category: str — optional category/topic to tag

Returns:
    status: "success" | "failed" | "captcha" | "auth_failed"
    post_url: str | None — URL of the published post
    error: str | None
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

logger = logging.getLogger(__name__)


async def run(context: dict[str, Any]) -> dict[str, Any]:
    """Post content to the Skool group feed.

    CONSTRAINT: If verify step fails, return 'failed' immediately.
    Never retry a verify failure — it may have posted and we risk duplicate.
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
    post_title: str = context.get("post_title", "")
    post_body: str = context.get("post_body", "")
    post_category: str = context.get("post_category", "")

    if not post_body:
        return {"status": "failed", "error": "post_body is required", "post_url": None}

    if not group_url:
        return {"status": "failed", "error": "group_url is required", "post_url": None}

    # Check auth failure halt
    if await check_auth_failures_and_halt(slack_webhook_url):
        return {"status": "auth_failed", "error": "Auth failure threshold reached", "post_url": None}

    session = PlaywrightSession(aggressive=aggressive)
    await session.start()

    try:
        page = await session.new_page()

        # Login check
        logged_in = await ensure_logged_in(page, group_url, slack_webhook_url)
        if not logged_in:
            return {"status": "auth_failed", "error": "Failed to log in", "post_url": None}

        # Navigate to group feed
        feed_url = group_url.rstrip("/") + "/feed"
        logger.info("Navigating to feed: %s", feed_url)
        await page.goto(feed_url, wait_until="domcontentloaded", timeout=30000)
        await session.human_delay(2.0, 3.5)

        if await check_for_captcha(page):
            return {"status": "captcha", "error": "CAPTCHA on feed page", "post_url": None}

        # Find and click compose / write-a-post button
        compose_btn = await page.query_selector(
            "button:has-text('Write a post'), "
            "button:has-text('Create post'), "
            "button:has-text('New post'), "
            "[data-testid='compose-button'], "
            "[placeholder*='write' i], "
            "[placeholder*='post' i], "
            "div[role='button']:has-text('Write')"
        )
        if not compose_btn:
            # Sometimes clicking the textarea-like area opens compose
            compose_area = await page.query_selector(
                "textarea[placeholder*='post' i], "
                "div[data-placeholder*='post' i]"
            )
            if compose_area:
                await compose_area.click()
            else:
                return {
                    "status": "failed",
                    "error": "Could not find compose button on feed",
                    "post_url": None,
                }
        else:
            await compose_btn.click()

        await session.human_delay(1.0, 2.0)

        # Wait for compose modal/editor to open
        editor_selector = (
            "div[contenteditable='true'], "
            "textarea[data-testid='post-editor'], "
            "div[data-testid='post-editor'], "
            ".ql-editor, "
            "[class*='postEditor'], "
            "[class*='post-editor']"
        )
        try:
            await page.wait_for_selector(editor_selector, timeout=10000)
        except Exception:
            return {
                "status": "failed",
                "error": "Post editor did not open",
                "post_url": None,
            }

        # Fill post title if provided
        if post_title:
            title_input = await page.query_selector(
                "input[placeholder*='title' i], "
                "input[data-testid='post-title'], "
                "[class*='postTitle'] input"
            )
            if title_input:
                await title_input.fill(post_title)
                await session.human_delay(0.3, 0.8)

        # Fill post body
        editor = await page.query_selector(editor_selector)
        if not editor:
            return {"status": "failed", "error": "Post editor not found after wait", "post_url": None}

        await editor.click()
        await session.human_delay(0.3, 0.6)

        # Type content — use keyboard.type to simulate human input
        await page.keyboard.type(post_body, delay=20 if not aggressive else 0)
        await session.human_delay(0.8, 1.5)

        # Select category if provided and if a dropdown exists
        if post_category:
            category_btn = await page.query_selector(
                "select[name*='category'], "
                "button[aria-label*='category' i], "
                "[data-testid='category-select']"
            )
            if category_btn:
                try:
                    await category_btn.click()
                    await session.human_delay(0.5, 1.0)
                    cat_option = await page.query_selector(
                        f"option:has-text('{post_category}'), "
                        f"li:has-text('{post_category}'), "
                        f"[data-value='{post_category}']"
                    )
                    if cat_option:
                        await cat_option.click()
                        await session.human_delay(0.3, 0.6)
                except Exception as e:
                    logger.debug("Category selection failed (non-critical): %s", e)

        # Submit the post
        submit_btn = await page.query_selector(
            "button[type='submit']:has-text('Post'), "
            "button:has-text('Publish'), "
            "button:has-text('Post'), "
            "[data-testid='submit-post'], "
            "button[aria-label*='post' i]:not([aria-label*='write' i])"
        )
        if not submit_btn:
            logger.warning("Submit button not found — attempting keyboard shortcut")
            await page.keyboard.press("Control+Return")
        else:
            await submit_btn.click()

        await session.human_delay(2.0, 4.0)

        # Verify post appeared in feed
        # CONSTRAINT: Do NOT retry if this fails — return "failed" immediately
        post_url = await _verify_post_appeared(page, post_body, post_title)
        if post_url is None:
            logger.warning(
                "Post verify step failed — not retrying (constraint: never retry verify failure)"
            )
            return {
                "status": "failed",
                "error": "Could not verify post appeared in feed — may or may not have posted",
                "post_url": None,
            }

        logger.info("Post published successfully: %s", post_url or "(url not captured)")
        return {"status": "success", "error": None, "post_url": post_url}

    except Exception as e:
        logger.exception("post_to_feed playbook raised: %s", e)
        return {"status": "failed", "error": str(e), "post_url": None}

    finally:
        await session.stop()


async def _verify_post_appeared(page: Any, body: str, title: str = "") -> str | None:
    """Verify the post appeared in feed. Returns post URL or None if not found.

    CRITICAL: This function MUST NOT be retried by the caller.
    """
    await asyncio.sleep(2.0)  # Extra wait for feed to refresh

    # Look for the post in the feed
    check_text = (title or body)[:80]

    # Try to find post element containing our text
    post_els = await page.query_selector_all(
        "[data-testid='post-item'], .post-item, .feed-post, [class*='postCard']"
    )

    for post_el in post_els[:10]:  # Check first 10 posts only
        try:
            text = await post_el.inner_text()
            if check_text[:30].lower() in text.lower():
                # Try to get post URL
                link = await post_el.query_selector("a[href*='/post/'], a[href*='/p/']")
                if link:
                    href = await link.get_attribute("href")
                    if href:
                        return href if href.startswith("http") else f"https://www.skool.com{href}"
                return ""  # Post found but URL not captured — still a success
        except Exception:
            continue

    # Fallback: check if compose area is now empty (post was submitted)
    compose = await page.query_selector(
        "div[contenteditable='true'], .ql-editor"
    )
    if compose:
        content = await compose.inner_text()
        if not content.strip() or content.strip() == "\n":
            return ""  # Editor cleared — optimistically assume post succeeded

    return None  # Cannot verify
