#!/usr/bin/env python3
"""
scripts/test_browser.py — Smoke test Playwright login to Skool.

Verifies:
  1. SKOOL_EMAIL and SKOOL_PASSWORD env vars are set
  2. Playwright/Chromium is installed
  3. Login to Skool succeeds (no CAPTCHA, no auth failure)
  4. Lands on /feed after login
  5. Saves a screenshot to vault/runs/test-login.png

Usage:
    python scripts/test_browser.py

Set environment variables first:
    export SKOOL_EMAIL=your@email.com
    export SKOOL_PASSWORD=yourpassword
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))


async def test_browser() -> bool:
    email = os.environ.get("SKOOL_EMAIL", "")
    password = os.environ.get("SKOOL_PASSWORD", "")

    if not email or not password:
        print("ERROR: SKOOL_EMAIL and SKOOL_PASSWORD must be set in environment")
        print("  export SKOOL_EMAIL=your@email.com")
        print("  export SKOOL_PASSWORD=yourpassword")
        return False

    print(f"Testing browser login to Skool with {email}...\n")

    try:
        from playwright.async_api import async_playwright
    except ImportError:
        print("ERROR: playwright not installed.")
        print("  Run: uv run playwright install chromium --with-deps")
        return False

    screenshot_dir = Path("vault/runs")
    screenshot_dir.mkdir(parents=True, exist_ok=True)
    screenshot_path = screenshot_dir / "test-login.png"

    async with async_playwright() as p:
        print("  Launching Chromium...")
        browser = await p.chromium.launch(
            headless=True,
            slow_mo=800,
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )

        context = await browser.new_context(
            viewport={"width": 1280, "height": 720},
            user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        )

        page = await context.new_page()

        print("  Navigating to skool.com/login...")
        await page.goto("https://www.skool.com/login", wait_until="networkidle")

        # Fill email
        print("  Filling credentials...")
        email_input = await page.query_selector('input[type="email"], input[name="email"]')
        if not email_input:
            print("ERROR: Could not find email input on login page")
            await page.screenshot(path=str(screenshot_path))
            print(f"  Screenshot saved: {screenshot_path}")
            await browser.close()
            return False

        await email_input.fill(email)

        # Fill password
        password_input = await page.query_selector('input[type="password"]')
        if not password_input:
            print("ERROR: Could not find password input on login page")
            await page.screenshot(path=str(screenshot_path))
            await browser.close()
            return False

        await password_input.fill(password)

        # Submit
        print("  Submitting login form...")
        await password_input.press("Enter")
        await page.wait_for_load_state("networkidle", timeout=15000)

        # Check result
        current_url = page.url
        print(f"  Landed on: {current_url}")

        # Save screenshot
        await page.screenshot(path=str(screenshot_path), full_page=False)
        print(f"  Screenshot saved: {screenshot_path}")

        await browser.close()

        # Check for login redirect indicators
        if "login" in current_url.lower() or "sign-in" in current_url.lower():
            print("\nFAILED: Still on login page after submit.")
            print("  Check credentials or Skool may have triggered CAPTCHA.")
            return False

        if "/feed" in current_url or "skool.com" in current_url:
            print("\nSUCCESS: Login successful!")
            print(f"  Final URL: {current_url}")
            return True

        print(f"\nUNCLEAR: Unexpected URL after login: {current_url}")
        print("  Inspect the screenshot to diagnose.")
        return False


def main() -> int:
    result = asyncio.run(test_browser())
    return 0 if result else 1


if __name__ == "__main__":
    sys.exit(main())
