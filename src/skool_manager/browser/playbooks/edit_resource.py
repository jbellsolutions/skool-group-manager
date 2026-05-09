"""
browser/playbooks/edit_resource.py — Edit a resource/classroom item in Skool.

CONSTRAINT: Broken resource links → PendingAction; NEVER auto-edit classroom content
unless this playbook is explicitly invoked with a confirmed update payload.

Steps:
  1. Check auth failure halt
  2. Navigate to the classroom/resource URL
  3. Find and click the Edit button (admin-only)
  4. Update the specified fields (title, description, URL)
  5. Save changes
  6. Verify saved

Context keys:
    group_url: str
    slack_webhook_url: str
    aggressive: bool
    resource_url: str — URL of the classroom resource to edit
    new_title: str | None — new title (if changing)
    new_description: str | None — new description (if changing)
    new_link_url: str | None — new URL if it's a link resource (if changing)

Returns:
    status: "success" | "failed" | "captcha" | "auth_failed"
    error: str | None
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


async def run(context: dict[str, Any]) -> dict[str, Any]:
    """Edit a Skool classroom resource.

    CONSTRAINT: Never auto-invoke this for broken links. Broken links → PendingAction.
    This playbook runs only when explicitly dispatched with confirmed update payload.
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
    resource_url: str = context.get("resource_url", "")
    new_title: str | None = context.get("new_title")
    new_description: str | None = context.get("new_description")
    new_link_url: str | None = context.get("new_link_url")

    if not resource_url:
        return {"status": "failed", "error": "resource_url is required"}

    if not any([new_title, new_description, new_link_url]):
        return {"status": "failed", "error": "At least one of new_title, new_description, or new_link_url is required"}

    if await check_auth_failures_and_halt(slack_webhook_url):
        return {"status": "auth_failed", "error": "Auth failure threshold reached"}

    session = PlaywrightSession(aggressive=aggressive)
    await session.start()

    try:
        page = await session.new_page()

        logged_in = await ensure_logged_in(page, group_url, slack_webhook_url)
        if not logged_in:
            return {"status": "auth_failed", "error": "Failed to log in"}

        logger.info("Navigating to resource: %s", resource_url)
        await page.goto(resource_url, wait_until="domcontentloaded", timeout=30000)
        await session.human_delay(2.0, 3.5)

        if await check_for_captcha(page):
            return {"status": "captcha", "error": "CAPTCHA on resource page"}

        if "login" in page.url.lower():
            return {"status": "auth_failed", "error": "Redirected to login — no admin access?"}

        # Find Edit button
        edit_btn = await page.query_selector(
            "button:has-text('Edit'), "
            "a:has-text('Edit'), "
            "[data-testid='edit-resource'], "
            "[aria-label*='edit' i], "
            "[class*='editButton'], "
            ".edit-btn"
        )
        if not edit_btn:
            return {
                "status": "failed",
                "error": "Edit button not found — may not have admin access to this resource",
            }

        await edit_btn.click()
        await session.human_delay(1.0, 2.0)

        # Wait for edit form
        try:
            await page.wait_for_selector(
                "form, [data-testid='edit-form'], [class*='editForm'], input[name='title']",
                timeout=10000,
            )
        except Exception:
            return {"status": "failed", "error": "Edit form did not appear"}

        # Update title
        if new_title:
            title_input = await page.query_selector(
                "input[name='title'], input[placeholder*='title' i], [data-testid='resource-title']"
            )
            if title_input:
                await title_input.triple_click()
                await title_input.fill(new_title)
                await session.human_delay(0.3, 0.7)

        # Update description
        if new_description:
            desc_input = await page.query_selector(
                "textarea[name='description'], "
                "div[contenteditable='true'][data-placeholder*='description' i], "
                "[data-testid='resource-description'], "
                ".description-editor"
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

        # Update link URL
        if new_link_url:
            url_input = await page.query_selector(
                "input[name='url'], input[type='url'], input[placeholder*='url' i], "
                "[data-testid='resource-url']"
            )
            if url_input:
                await url_input.triple_click()
                await url_input.fill(new_link_url)
                await session.human_delay(0.3, 0.7)

        # Save changes
        save_btn = await page.query_selector(
            "button[type='submit']:has-text('Save'), "
            "button:has-text('Save changes'), "
            "button:has-text('Update'), "
            "[data-testid='save-resource']"
        )
        if not save_btn:
            return {"status": "failed", "error": "Save button not found in edit form"}

        await save_btn.click()
        await session.human_delay(2.0, 3.5)

        # Verify saved — look for success toast or check field values
        success_el = await page.query_selector(
            ".success-toast, [role='status']:has-text('saved'), "
            "[class*='successMessage'], [aria-label*='success' i]"
        )
        if success_el:
            logger.info("Resource updated successfully: %s", resource_url)
            return {"status": "success", "error": None}

        # Check for error
        error_el = await page.query_selector("[role='alert'], .error-toast, [class*='errorMessage']")
        if error_el:
            error_text = await error_el.inner_text()
            return {"status": "failed", "error": f"Save error: {error_text.strip()[:200]}"}

        # Soft verify: no longer in edit mode
        edit_form = await page.query_selector("form [type='submit']")
        if not edit_form:
            logger.info("Resource update completed (edit form closed)")
            return {"status": "success", "error": None}

        return {"status": "failed", "error": "Could not verify resource was saved"}

    except Exception as e:
        logger.exception("edit_resource playbook raised: %s", e)
        return {"status": "failed", "error": str(e)}

    finally:
        await session.stop()
