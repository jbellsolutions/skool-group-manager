"""
browser/session.py — Playwright session management with auth persistence.

Design decisions (Gap #4 — Option B, Gap #15):
  - One Playwright browser instance per process
  - asyncio.Lock serializes all browser access across concurrent agents
  - Cookie persistence: vault/secrets/cookies.json (gitignored)
  - Anti-automation: slow_mo=1200, random delays 1.5–4.0s unless aggressive_automation=True
  - 3 consecutive auth failures → halt all browser agents + Slack alert (Gap #20)

Usage (agents always go through run_playbook_exclusive):
    from skool_manager.browser.session import get_session, run_playbook_exclusive

    result = await run_playbook_exclusive("send-dm", context)
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import random
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from playwright.async_api import Browser, BrowserContext, Page, async_playwright

logger = logging.getLogger(__name__)

COOKIES_PATH = Path("vault/secrets/cookies.json")
AUTH_FAILURES_HALT_THRESHOLD = 3

# ---------------------------------------------------------------------------
# Browser lock singleton (Gap #15)
# ---------------------------------------------------------------------------

_BROWSER_LOCK: asyncio.Lock | None = None
_BROWSER: Browser | None = None
_CONTEXT: BrowserContext | None = None


def initialize_browser_lock() -> None:
    """Initialize browser lock in the event loop. Call from main.py lifespan."""
    global _BROWSER_LOCK
    _BROWSER_LOCK = asyncio.Lock()


def _get_browser_lock() -> asyncio.Lock:
    global _BROWSER_LOCK
    if _BROWSER_LOCK is None:
        _BROWSER_LOCK = asyncio.Lock()
    return _BROWSER_LOCK


# ---------------------------------------------------------------------------
# Playwright session
# ---------------------------------------------------------------------------


class PlaywrightSession:
    """Manages a persistent Playwright browser session with cookie persistence."""

    def __init__(self, aggressive: bool = False) -> None:
        self.aggressive = aggressive
        self._playwright = None
        self._browser: Browser | None = None
        self._context: BrowserContext | None = None

    async def start(self) -> None:
        """Start Playwright, launch browser, load saved cookies if any."""
        self._playwright = await async_playwright().start()
        slow_mo = 0 if self.aggressive else 1200
        self._browser = await self._playwright.chromium.launch(
            headless=True,
            slow_mo=slow_mo,
            args=[
                "--no-sandbox",
                "--disable-blink-features=AutomationControlled",
                "--disable-dev-shm-usage",
            ],
        )
        self._context = await self._browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            ),
            viewport={"width": 1280, "height": 800},
        )
        await self._load_cookies()

    async def stop(self) -> None:
        """Save cookies and shut down browser."""
        await self._save_cookies()
        if self._context:
            await self._context.close()
        if self._browser:
            await self._browser.close()
        if self._playwright:
            await self._playwright.stop()

    async def new_page(self) -> Page:
        """Open a new browser page."""
        if not self._context:
            raise RuntimeError("Session not started — call start() first")
        return await self._context.new_page()

    async def _load_cookies(self) -> None:
        """Load saved cookies from vault/secrets/cookies.json if present."""
        if not COOKIES_PATH.exists():
            return
        try:
            cookies = json.loads(COOKIES_PATH.read_text())
            if cookies and self._context:
                await self._context.add_cookies(cookies)
                logger.debug("Loaded %d saved cookies", len(cookies))
        except (json.JSONDecodeError, Exception) as e:
            logger.warning("Failed to load cookies: %s", e)

    async def _save_cookies(self) -> None:
        """Persist current cookies to vault/secrets/cookies.json."""
        if not self._context:
            return
        try:
            COOKIES_PATH.parent.mkdir(parents=True, exist_ok=True)
            cookies = await self._context.cookies()
            COOKIES_PATH.write_text(json.dumps(cookies, indent=2))
            logger.debug("Saved %d cookies", len(cookies))
        except Exception as e:
            logger.warning("Failed to save cookies: %s", e)

    async def human_delay(self, min_s: float = 1.5, max_s: float = 4.0) -> None:
        """Sleep a random human-like duration (skipped in aggressive mode)."""
        if not self.aggressive:
            await asyncio.sleep(random.uniform(min_s, max_s))


# ---------------------------------------------------------------------------
# Module-level session singleton
# ---------------------------------------------------------------------------

_session: PlaywrightSession | None = None


async def get_session(aggressive: bool = False) -> PlaywrightSession:
    """Return the module-level session, starting it if needed."""
    global _session
    if _session is None:
        _session = PlaywrightSession(aggressive=aggressive)
        await _session.start()
    return _session


async def close_session() -> None:
    """Close the module-level session."""
    global _session
    if _session is not None:
        await _session.stop()
        _session = None


# ---------------------------------------------------------------------------
# Auth failure handling (Gap #20)
# ---------------------------------------------------------------------------


async def check_auth_failures_and_halt(
    slack_webhook_url: str = "",
) -> bool:
    """Check auth failure count. If >= threshold, halt and alert. Returns True if halted."""
    from skool_manager.vault.reader import read_auth_failure_count
    from skool_manager.tools.slack_client import post_auth_failure_alert

    count = read_auth_failure_count()
    if count >= AUTH_FAILURES_HALT_THRESHOLD:
        logger.error(
            "Auth failure threshold reached (%d). Halting all browser agents.", count
        )
        if slack_webhook_url:
            await post_auth_failure_alert(slack_webhook_url, count)
        return True
    return False


async def record_auth_success() -> None:
    """Reset auth failure counter after successful login."""
    from skool_manager.vault.writer import reset_auth_failure_count
    reset_auth_failure_count()


async def record_auth_failure(slack_webhook_url: str = "") -> int:
    """Increment auth failure counter and halt if threshold reached. Returns new count."""
    from skool_manager.vault.writer import increment_auth_failure_count
    from skool_manager.tools.slack_client import post_auth_failure_alert

    count = increment_auth_failure_count()
    logger.warning("Auth failure #%d recorded", count)

    if count >= AUTH_FAILURES_HALT_THRESHOLD:
        logger.error("Consecutive auth failures: %d. Sending Slack alert.", count)
        if slack_webhook_url:
            await post_auth_failure_alert(slack_webhook_url, count)

    return count


# ---------------------------------------------------------------------------
# Captcha detection
# ---------------------------------------------------------------------------


async def check_for_captcha(page: Page) -> bool:
    """Return True if a CAPTCHA is detected on the current page."""
    captcha_indicators = [
        "iframe[src*='recaptcha']",
        "iframe[src*='hcaptcha']",
        ".g-recaptcha",
        ".h-captcha",
        "[data-sitekey]",
        "div#captcha",
    ]
    for selector in captcha_indicators:
        try:
            el = await page.query_selector(selector)
            if el:
                return True
        except Exception:
            pass
    return False


# ---------------------------------------------------------------------------
# Login helper
# ---------------------------------------------------------------------------


async def ensure_logged_in(
    page: Page,
    group_url: str,
    slack_webhook_url: str = "",
) -> bool:
    """Navigate to group URL and log in if needed. Returns False if login fails."""
    try:
        await page.goto(group_url, wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(2)

        # Check if already logged in
        is_logged_in = await page.query_selector(
            "[data-testid='user-avatar'], .user-avatar, .profile-menu, .user-menu"
        )
        if is_logged_in:
            await record_auth_success()
            return True

        # Check for captcha before attempting login
        if await check_for_captcha(page):
            logger.warning("CAPTCHA detected on group page before login attempt")
            return False

        # Navigate to login
        await page.goto("https://www.skool.com/login", wait_until="domcontentloaded")
        await asyncio.sleep(1)

        # Fill credentials
        email = os.environ.get("SKOOL_EMAIL", "")
        password = os.environ.get("SKOOL_PASSWORD", "")
        if not email or not password:
            logger.error("SKOOL_EMAIL or SKOOL_PASSWORD not set")
            return False

        email_input = await page.query_selector("input[type='email'], input[name='email']")
        if email_input:
            await email_input.fill(email)

        pw_input = await page.query_selector("input[type='password'], input[name='password']")
        if pw_input:
            await pw_input.fill(password)

        submit = await page.query_selector("button[type='submit']")
        if submit:
            await submit.click()

        await page.wait_for_load_state("networkidle", timeout=15000)
        await asyncio.sleep(2)

        # Check captcha post-submit
        if await check_for_captcha(page):
            logger.warning("CAPTCHA detected after login attempt")
            return False

        # Verify login succeeded
        await page.goto(group_url, wait_until="domcontentloaded")
        await asyncio.sleep(2)

        is_logged_in = await page.query_selector(
            "[data-testid='user-avatar'], .user-avatar, .profile-menu, .user-menu"
        )
        if is_logged_in:
            await record_auth_success()
            logger.info("Successfully logged in to Skool")
            return True

        await record_auth_failure(slack_webhook_url)
        return False

    except Exception as e:
        logger.error("Login failed with exception: %s", e)
        await record_auth_failure(slack_webhook_url)
        return False


# ---------------------------------------------------------------------------
# Public dispatcher (used by all agents)
# ---------------------------------------------------------------------------


async def run_playbook_exclusive(
    name: str,
    context: dict[str, Any],
) -> dict[str, Any]:
    """Acquire browser lock, run playbook, release lock.

    This is the ONLY entry point agents should use for browser actions.
    Non-browser work (LLM calls, file I/O) remains parallel.
    """
    async with _get_browser_lock():
        from skool_manager.browser.runner import run_playbook
        return await run_playbook(name, context)
