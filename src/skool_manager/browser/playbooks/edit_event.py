"""
browser/playbooks/edit_event.py — Edit a scheduled event in the Skool group.

Steps:
  1. Check auth failure halt
  2. Navigate to the events/calendar section
  3. Find the target event by title or direct URL
  4. Click Edit
  5. Update specified fields (title, description, date/time, platform URL)
  6. Save
  7. Verify saved

Context keys:
    group_url: str
    slack_webhook_url: str
    aggressive: bool
    event_url: str | None — direct URL to the event (preferred)
    event_title: str | None — title to search for if event_url not provided
    new_title: str | None
    new_description: str | None
    new_datetime: str | None — ISO 8601 datetime string
    new_platform_url: str | None — Zoom/Meet link

Returns:
    status: "success" | "failed" | "captcha" | "auth_failed"
    error: str | None
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


async def run(context: dict[str, Any]) -> dict[str, Any]:
    """Edit a Skool group event."""
    from skool_manager.browser.session import (
        PlaywrightSession,
        check_auth_failures_and_halt,
        check_for_captcha,
        ensure_logged_in,
    )

    group_url: str = context.get("group_url", "")
    slack_webhook_url: str = context.get("slack_webhook_url", "")
    aggressive: bool = context.get("aggressive", False)
    event_url: str | None = context.get("event_url")
    event_title: str | None = context.get("event_title")
    new_title: str | None = context.get("new_title")
    new_description: str | None = context.get("new_description")
    new_datetime: str | None = context.get("new_datetime")
    new_platform_url: str | None = context.get("new_platform_url")

    if not event_url and not event_title:
        return {"status": "failed", "error": "Either event_url or event_title is required"}

    if not any([new_title, new_description, new_datetime, new_platform_url]):
        return {"status": "failed", "error": "At least one update field is required"}

    if await check_auth_failures_and_halt(slack_webhook_url):
        return {"status": "auth_failed", "error": "Auth failure threshold reached"}

    session = PlaywrightSession(aggressive=aggressive)
    await session.start()

    try:
        page = await session.new_page()

        logged_in = await ensure_logged_in(page, group_url, slack_webhook_url)
        if not logged_in:
            return {"status": "auth_failed", "error": "Failed to log in"}

        # Navigate to event — direct URL if available, else search in events section
        if event_url:
            target_url = event_url
        else:
            target_url = group_url.rstrip("/") + "/events"

        logger.info("Navigating to: %s", target_url)
        await page.goto(target_url, wait_until="domcontentloaded", timeout=30000)
        await session.human_delay(2.0, 3.5)

        if await check_for_captcha(page):
            return {"status": "captcha", "error": "CAPTCHA on events page"}

        if "login" in page.url.lower():
            return {"status": "auth_failed", "error": "Redirected to login"}

        # If we're on events list, find and click the specific event
        if not event_url and event_title:
            event_link = await page.query_selector(
                f"a:has-text('{event_title}'), "
                f"[data-testid='event-item']:has-text('{event_title}'), "
                f"[class*='eventCard']:has-text('{event_title}')"
            )
            if not event_link:
                return {
                    "status": "failed",
                    "error": f"Event '{event_title}' not found in events list",
                }
            await event_link.click()
            await session.human_delay(1.5, 3.0)
            await page.wait_for_load_state("domcontentloaded")

        # Find Edit button on event page
        edit_btn = await page.query_selector(
            "button:has-text('Edit'), "
            "a:has-text('Edit event'), "
            "[data-testid='edit-event'], "
            "[aria-label*='edit event' i]"
        )
        if not edit_btn:
            return {
                "status": "failed",
                "error": "Edit button not found — may not have admin access to this event",
            }

        await edit_btn.click()
        await session.human_delay(1.0, 2.0)

        # Wait for edit form
        try:
            await page.wait_for_selector(
                "form, input[name='title'], [data-testid='event-edit-form']",
                timeout=10000,
            )
        except Exception:
            return {"status": "failed", "error": "Event edit form did not appear"}

        # Update title
        if new_title:
            title_input = await page.query_selector(
                "input[name='title'], input[placeholder*='title' i], [data-testid='event-title']"
            )
            if title_input:
                await title_input.triple_click()
                await title_input.fill(new_title)
                await session.human_delay(0.3, 0.7)

        # Update description
        if new_description:
            desc_input = await page.query_selector(
                "textarea[name='description'], "
                "div[contenteditable='true'], "
                "[data-testid='event-description']"
            )
            if desc_input:
                tag = await desc_input.evaluate("el => el.tagName.toLowerCase()")
                if tag == "textarea":
                    await desc_input.triple_click()
                    await desc_input.fill(new_description)
                else:
                    await desc_input.triple_click()
                    await page.keyboard.type(new_description, delay=15 if not aggressive else 0)
                await session.human_delay(0.3, 0.7)

        # Update platform URL (Zoom/Meet link)
        if new_platform_url:
            platform_input = await page.query_selector(
                "input[name*='url'], input[placeholder*='zoom' i], input[placeholder*='meet' i], "
                "input[placeholder*='link' i], input[type='url'], [data-testid='event-platform-url']"
            )
            if platform_input:
                await platform_input.triple_click()
                await platform_input.fill(new_platform_url)
                await session.human_delay(0.3, 0.7)

        # Update date/time (complex — only attempt if a datetime input is found)
        if new_datetime:
            await _update_datetime_field(page, new_datetime, aggressive)

        # Save
        save_btn = await page.query_selector(
            "button[type='submit']:has-text('Save'), "
            "button:has-text('Save changes'), "
            "button:has-text('Update event'), "
            "[data-testid='save-event']"
        )
        if not save_btn:
            return {"status": "failed", "error": "Save button not found"}

        await save_btn.click()
        await session.human_delay(2.0, 3.5)

        # Verify
        success_el = await page.query_selector(
            ".success-toast, [role='status'], [class*='successMessage']"
        )
        if success_el:
            logger.info("Event updated successfully")
            return {"status": "success", "error": None}

        error_el = await page.query_selector("[role='alert'], .error-toast")
        if error_el:
            error_text = await error_el.inner_text()
            return {"status": "failed", "error": f"Save error: {error_text.strip()[:200]}"}

        # Soft verify: form closed
        form_open = await page.query_selector("button[type='submit']")
        if not form_open:
            return {"status": "success", "error": None}

        return {"status": "failed", "error": "Could not verify event was saved"}

    except Exception as e:
        logger.exception("edit_event playbook raised: %s", e)
        return {"status": "failed", "error": str(e)}

    finally:
        await session.stop()


async def _update_datetime_field(page: Any, new_datetime: str, aggressive: bool) -> None:
    """Attempt to update a datetime field. Best-effort — logs on failure."""
    try:
        # ISO 8601: YYYY-MM-DDTHH:MM:SS
        # Browsers typically render datetime-local as "YYYY-MM-DDThh:mm"
        dt_input = await page.query_selector(
            "input[type='datetime-local'], input[type='date'], "
            "[data-testid='event-datetime'], input[name*='date']"
        )
        if not dt_input:
            return

        # Format: YYYY-MM-DDTHH:MM (strip seconds)
        formatted = new_datetime[:16] if len(new_datetime) >= 16 else new_datetime
        await dt_input.triple_click()
        await dt_input.fill(formatted)
        import asyncio
        await asyncio.sleep(0.3)
    except Exception as e:
        logger.debug("Datetime update attempt failed (non-critical): %s", e)
