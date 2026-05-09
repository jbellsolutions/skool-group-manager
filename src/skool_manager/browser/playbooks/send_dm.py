"""
browser/playbooks/send_dm.py — Send a direct message to a Skool member.

Spec: browser/playbooks/send-dm.yaml
Steps:
  1. Check auth failure halt
  2. Check DM cap (daily_outreach_target)
  3. Navigate to member profile URL
  4. Click "Message" button
  5. Type message content
  6. Click send
  7. Verify message sent (check sent confirmation)
  8. Increment DM counter

Context keys:
    group_url: str
    slack_webhook_url: str
    aggressive: bool
    recipient_username: str
    recipient_profile_url: str
    message_text: str
    daily_outreach_target: int — daily DM cap
    dm_date: str — YYYY-MM-DD for counter (defaults to today)
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any

logger = logging.getLogger(__name__)


async def run(context: dict[str, Any]) -> dict[str, Any]:
    """Send a DM to a Skool member.

    Returns:
        status: "success" | "failed" | "captcha" | "auth_failed" | "skipped"
        error: str | None
        recipient: str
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
    recipient_username: str = context.get("recipient_username", "")
    recipient_profile_url: str = context.get("recipient_profile_url", "")
    message_text: str = context.get("message_text", "")
    daily_outreach_target: int = context.get("daily_outreach_target", 25)
    dm_date: str = context.get("dm_date", date.today().isoformat())

    if not recipient_username or not message_text:
        return {
            "status": "failed",
            "error": "recipient_username and message_text are required",
            "recipient": recipient_username,
        }

    # Derive profile URL if not provided
    if not recipient_profile_url:
        recipient_profile_url = f"https://www.skool.com/@{recipient_username}"

    # Check auth failure halt
    if await check_auth_failures_and_halt(slack_webhook_url):
        return {
            "status": "auth_failed",
            "error": "Auth failure threshold reached",
            "recipient": recipient_username,
        }

    # Check DM cap
    from skool_manager.tools.dm_counter import can_send_dm
    if not await can_send_dm(dm_date, daily_outreach_target):
        logger.info("DM cap reached (%d) — skipping DM to %s", daily_outreach_target, recipient_username)
        return {
            "status": "skipped",
            "error": f"Daily DM cap ({daily_outreach_target}) reached",
            "recipient": recipient_username,
        }

    session = PlaywrightSession(aggressive=aggressive)
    await session.start()

    try:
        page = await session.new_page()

        # Login check
        logged_in = await ensure_logged_in(page, group_url, slack_webhook_url)
        if not logged_in:
            return {"status": "auth_failed", "error": "Failed to log in", "recipient": recipient_username}

        # Navigate to member profile
        logger.info("Navigating to profile: %s", recipient_profile_url)
        await page.goto(recipient_profile_url, wait_until="domcontentloaded", timeout=30000)
        await session.human_delay(1.5, 3.0)

        if await check_for_captcha(page):
            return {"status": "captcha", "error": "CAPTCHA on member profile", "recipient": recipient_username}

        # Verify we're on the right profile (not redirected to login)
        if "login" in page.url.lower():
            return {"status": "auth_failed", "error": "Redirected to login on profile page", "recipient": recipient_username}

        # Find and click the Message button
        message_btn = await page.query_selector(
            "button:has-text('Message'), a:has-text('Message'), "
            "[data-testid='message-button'], button[aria-label*='message' i]"
        )
        if not message_btn:
            logger.warning("No Message button found on profile page for %s", recipient_username)
            return {
                "status": "failed",
                "error": f"Message button not found on {recipient_profile_url}",
                "recipient": recipient_username,
            }

        await message_btn.click()
        await session.human_delay(1.0, 2.0)

        # Wait for message compose area to appear
        compose_selector = (
            "textarea[placeholder*='message' i], "
            "div[contenteditable='true'][data-placeholder*='message' i], "
            "div[contenteditable='true'], "
            "textarea"
        )
        try:
            await page.wait_for_selector(compose_selector, timeout=10000)
        except Exception:
            return {
                "status": "failed",
                "error": "Message compose area did not appear",
                "recipient": recipient_username,
            }

        await session.human_delay(0.5, 1.0)

        # Type message
        compose = await page.query_selector(compose_selector)
        if not compose:
            return {
                "status": "failed",
                "error": "Could not locate compose area after wait",
                "recipient": recipient_username,
            }

        # Use fill for textarea, type for contenteditable (to simulate human input)
        tag = await compose.evaluate("el => el.tagName.toLowerCase()")
        if tag == "textarea":
            await compose.fill(message_text)
        else:
            await compose.click()
            await page.keyboard.type(message_text, delay=30 if not aggressive else 0)

        await session.human_delay(0.5, 1.5)

        # Send the message
        send_btn = await page.query_selector(
            "button[type='submit']:has-text('Send'), "
            "button:has-text('Send'), "
            "[data-testid='send-button'], "
            "button[aria-label*='send' i]"
        )
        if not send_btn:
            # Try pressing Enter as fallback
            await page.keyboard.press("Enter")
        else:
            await send_btn.click()

        await session.human_delay(1.5, 3.0)

        # Verify send succeeded — check for message appearing in thread
        # or check that compose area is now empty
        verify_sent = await _verify_message_sent(page, message_text)
        if not verify_sent:
            logger.warning("Could not verify message sent to %s — treating as failed", recipient_username)
            return {
                "status": "failed",
                "error": "Could not verify message was sent",
                "recipient": recipient_username,
            }

        # Mark DM as sent in counter
        from skool_manager.tools.dm_counter import mark_dm_sent
        await mark_dm_sent(recipient_username, dm_date)
        logger.info("DM sent to %s", recipient_username)

        return {"status": "success", "error": None, "recipient": recipient_username}

    except Exception as e:
        logger.exception("send_dm playbook raised: %s", e)
        return {"status": "failed", "error": str(e), "recipient": recipient_username}

    finally:
        await session.stop()


async def _verify_message_sent(page: Any, message_text: str) -> bool:
    """Verify the message was sent by checking for confirmation signals."""
    # Method 1: Check that compose area is now empty (message was sent)
    compose = await page.query_selector(
        "textarea, div[contenteditable='true']"
    )
    if compose:
        content = await compose.input_value() if await compose.evaluate(
            "el => el.tagName.toLowerCase()"
        ) == "textarea" else await compose.inner_text()
        if not content.strip():
            return True  # Compose area cleared — message sent

    # Method 2: Check for the message appearing in chat thread
    # Look for the sent message text in a message bubble
    try:
        # Short wait for message to appear
        import asyncio
        await asyncio.sleep(1.0)
    except Exception:
        pass

    # Check if message text appears in a sent message element
    sent_selectors = [
        ".message-bubble", "[class*='messageBubble']",
        ".sent-message", "[data-testid='message-sent']",
        "[class*='outgoing']", "[class*='sent']",
    ]
    for sel in sent_selectors:
        els = await page.query_selector_all(sel)
        for el in els:
            text = await el.inner_text()
            # Check for first 50 chars of message
            if message_text[:50].lower() in text.lower():
                return True

    # Method 3: No error toast visible
    error_els = await page.query_selector_all(
        ".error-toast, [role='alert'], [class*='errorMessage'], [class*='error-message']"
    )
    if not error_els:
        # No error — optimistically assume success
        return True

    return False
