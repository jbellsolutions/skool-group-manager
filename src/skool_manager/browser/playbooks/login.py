"""
browser/playbooks/login.py — Login to Skool.com and persist session cookies.

Spec: browser/playbooks/login.yaml
Steps:
  1. Navigate to skool.com/login
  2. Fill email + password from SKOOL_EMAIL / SKOOL_PASSWORD env vars
  3. Click sign-in button
  4. Wait for redirect to /feed
  5. Save cookies to vault/secrets/cookies.json

Context keys:
    group_url: str — used to verify post-login group access
    slack_webhook_url: str — for auth failure alerts
    aggressive: bool — skip human delays (dev/test only)
"""

from __future__ import annotations

import logging
import os
from typing import Any

logger = logging.getLogger(__name__)

LOGIN_URL = "https://www.skool.com/login"
FEED_SUFFIX = "/feed"


async def run(context: dict[str, Any]) -> dict[str, Any]:
    """Login to Skool and persist session cookies.

    Returns:
        status: "success" | "failed" | "captcha"
        error: str | None
    """
    from skool_manager.browser.session import (
        PlaywrightSession,
        check_for_captcha,
        record_auth_failure,
        record_auth_success,
    )

    group_url: str = context.get("group_url", "https://www.skool.com")
    slack_webhook_url: str = context.get("slack_webhook_url", "")
    aggressive: bool = context.get("aggressive", False)

    email = os.environ.get("SKOOL_EMAIL", "")
    password = os.environ.get("SKOOL_PASSWORD", "")
    if not email or not password:
        return {
            "status": "failed",
            "error": "SKOOL_EMAIL or SKOOL_PASSWORD not set in environment",
        }

    session = PlaywrightSession(aggressive=aggressive)
    await session.start()

    try:
        page = await session.new_page()

        # Navigate to login page
        logger.info("Navigating to %s", LOGIN_URL)
        await page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=30000)
        await session.human_delay(1.0, 2.0)

        # Check for captcha before filling credentials
        if await check_for_captcha(page):
            logger.warning("CAPTCHA detected on login page")
            return {"status": "captcha", "error": "CAPTCHA detected before login"}

        # Fill email
        email_selector = "input[type='email'], input[name='email'], input[placeholder*='email' i]"
        await page.wait_for_selector(email_selector, timeout=10000)
        await page.fill(email_selector, email)
        await session.human_delay(0.3, 0.8)

        # Fill password
        pw_selector = "input[type='password'], input[name='password']"
        await page.fill(pw_selector, password)
        await session.human_delay(0.5, 1.2)

        # Click submit
        submit_selector = "button[type='submit'], button:has-text('Sign in'), button:has-text('Log in')"
        submit = await page.query_selector(submit_selector)
        if not submit:
            return {"status": "failed", "error": "Could not find submit button on login page"}
        await submit.click()

        # Wait for navigation
        try:
            await page.wait_for_load_state("networkidle", timeout=20000)
        except Exception:
            pass  # Timeout OK — some pages don't reach networkidle
        await session.human_delay(1.5, 3.0)

        # Check captcha post-submit
        if await check_for_captcha(page):
            logger.warning("CAPTCHA detected after login attempt")
            await record_auth_failure(slack_webhook_url)
            return {"status": "captcha", "error": "CAPTCHA detected after login submission"}

        # Verify login succeeded — check URL or avatar presence
        current_url = page.url
        is_on_feed = FEED_SUFFIX in current_url or "skool.com" in current_url
        avatar = await page.query_selector(
            "[data-testid='user-avatar'], .user-avatar, .profile-menu, nav [href*='/@']"
        )

        if not avatar and "login" in current_url.lower():
            logger.warning("Still on login page after submit — login failed")
            await record_auth_failure(slack_webhook_url)
            return {"status": "failed", "error": "Login failed — credentials rejected or page error"}

        # Navigate to group URL to verify access
        if group_url and group_url != "https://www.skool.com":
            logger.info("Verifying group access at %s", group_url)
            await page.goto(group_url, wait_until="domcontentloaded", timeout=30000)
            await session.human_delay(1.0, 2.0)

            # Redirected to login? Auth failed.
            if "login" in page.url.lower():
                await record_auth_failure(slack_webhook_url)
                return {"status": "failed", "error": "Group requires login — credentials may be wrong"}

        await record_auth_success()
        logger.info("Skool login successful")
        return {"status": "success", "error": None}

    except Exception as e:
        logger.exception("Login playbook raised: %s", e)
        await record_auth_failure(slack_webhook_url)
        return {"status": "failed", "error": str(e)}

    finally:
        await session.stop()
