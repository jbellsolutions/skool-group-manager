"""
browser/playbooks/scrape_members.py — Scrape member list + activity feed.

Spec: browser/playbooks/scrape-activity.yaml
Steps:
  1. Ensure logged in (via ensure_logged_in from session.py)
  2. Navigate to group members tab
  3. Paginate through all pages (Gap #19: max_scrape_pages cap)
  4. Extract member records: username, display_name, skool_join_date, profile_url
  5. Navigate to group feed / activity tab
  6. Extract recent activity: username → last_post_date
  7. Return structured data

Context keys:
    group_url: str
    group_slug: str — used to build /members URL
    slack_webhook_url: str
    aggressive: bool
    max_scrape_pages: int — safety cap (default: 10) from config.features.max_scrape_pages

Returns:
    status: "success" | "failed" | "captcha" | "auth_failed"
    members: list[{username, display_name, skool_join_date, profile_url}]
    activity_feed: list[{username, last_post_date}]
    error: str | None
"""

from __future__ import annotations

import logging
import re
from datetime import date
from typing import Any

logger = logging.getLogger(__name__)


async def run(context: dict[str, Any]) -> dict[str, Any]:
    """Scrape Skool members list and recent activity feed."""
    from skool_manager.browser.session import (
        PlaywrightSession,
        check_auth_failures_and_halt,
        check_for_captcha,
        ensure_logged_in,
    )

    group_url: str = context.get("group_url", "")
    group_slug: str = context.get("group_slug", "")
    slack_webhook_url: str = context.get("slack_webhook_url", "")
    aggressive: bool = context.get("aggressive", False)
    max_scrape_pages: int = context.get("max_scrape_pages", 10)

    if not group_url:
        return {"status": "failed", "error": "group_url not provided in context", "members": [], "activity_feed": []}

    # Check auth failure halt
    if await check_auth_failures_and_halt(slack_webhook_url):
        return {"status": "auth_failed", "error": "Auth failure threshold reached", "members": [], "activity_feed": []}

    session = PlaywrightSession(aggressive=aggressive)
    await session.start()

    try:
        page = await session.new_page()

        # Login check
        logged_in = await ensure_logged_in(page, group_url, slack_webhook_url)
        if not logged_in:
            return {"status": "auth_failed", "error": "Failed to log in", "members": [], "activity_feed": []}

        # Derive members URL
        members_url = _build_members_url(group_url, group_slug)
        logger.info("Navigating to members tab: %s", members_url)
        await page.goto(members_url, wait_until="domcontentloaded", timeout=30000)
        await session.human_delay(2.0, 3.5)

        if await check_for_captcha(page):
            return {"status": "captcha", "error": "CAPTCHA on members page", "members": [], "activity_feed": []}

        # Scrape members with pagination
        members = await _scrape_all_members(page, session, max_scrape_pages)
        logger.info("Scraped %d members", len(members))

        # Scrape activity feed
        activity_feed = await _scrape_activity_feed(page, session, group_url)
        logger.info("Scraped %d activity entries", len(activity_feed))

        return {
            "status": "success",
            "members": members,
            "activity_feed": activity_feed,
            "error": None,
        }

    except Exception as e:
        logger.exception("scrape_members playbook raised: %s", e)
        return {"status": "failed", "error": str(e), "members": [], "activity_feed": []}

    finally:
        await session.stop()


def _build_members_url(group_url: str, group_slug: str) -> str:
    """Build the /members URL from the group URL."""
    base = group_url.rstrip("/")
    # Try slug-based path first: skool.com/<slug>/members
    if group_slug:
        return f"https://www.skool.com/{group_slug}/members"
    # Fall back to appending /members
    if not base.endswith("/members"):
        return f"{base}/members"
    return base


async def _scrape_all_members(page: Any, session: Any, max_pages: int) -> list[dict[str, Any]]:
    """Paginate through member list, extract all members."""
    all_members: list[dict[str, Any]] = []
    today = date.today().isoformat()

    for page_num in range(1, max_pages + 1):
        logger.debug("Scraping members page %d", page_num)

        # Extract members from current page
        page_members = await _extract_members_from_page(page)
        if not page_members:
            logger.debug("No members found on page %d — stopping", page_num)
            break

        all_members.extend(page_members)

        # Try to find and click "next page" button
        next_btn = await page.query_selector(
            "[data-testid='next-page'], button[aria-label='Next page'], "
            ".pagination-next:not([disabled]), a[rel='next']"
        )
        if not next_btn:
            logger.debug("No next-page button found — all pages scraped")
            break

        is_enabled = await next_btn.is_enabled()
        if not is_enabled:
            logger.debug("Next-page button disabled — all pages scraped")
            break

        await next_btn.click()
        await session.human_delay(1.5, 3.0)
        try:
            await page.wait_for_load_state("networkidle", timeout=10000)
        except Exception:
            await session.human_delay(1.0, 2.0)

    return all_members


async def _extract_members_from_page(page: Any) -> list[dict[str, Any]]:
    """Extract member data from the currently rendered members page."""
    members = []

    # Try multiple possible member card selectors
    member_cards = await page.query_selector_all(
        "[data-testid='member-card'], .member-card, .member-item, "
        "[class*='memberCard'], [class*='member-row']"
    )

    if not member_cards:
        # Fallback: look for links to member profiles (/@username pattern)
        member_links = await page.query_selector_all("a[href*='/@']")
        for link in member_links:
            href = await link.get_attribute("href")
            if not href:
                continue
            username = _extract_username_from_href(href)
            if not username:
                continue
            display_name = await link.inner_text() or username
            members.append({
                "username": username,
                "display_name": display_name.strip(),
                "skool_join_date": None,
                "profile_url": _normalize_profile_url(href),
            })
        return _dedupe_members(members)

    for card in member_cards:
        try:
            member = await _extract_member_from_card(card)
            if member:
                members.append(member)
        except Exception as e:
            logger.debug("Failed to extract member from card: %s", e)

    return _dedupe_members(members)


async def _extract_member_from_card(card: Any) -> dict[str, Any] | None:
    """Extract structured data from a single member card element."""
    # Profile link
    profile_link = await card.query_selector("a[href*='/@']")
    if not profile_link:
        return None

    href = await profile_link.get_attribute("href") or ""
    username = _extract_username_from_href(href)
    if not username:
        return None

    # Display name
    name_el = await card.query_selector(
        "[data-testid='member-name'], .member-name, [class*='memberName'], h3, h4"
    )
    if name_el:
        display_name = (await name_el.inner_text()).strip()
    else:
        display_name = (await profile_link.inner_text()).strip() or username

    # Join date — look for date-like text
    join_date = None
    date_el = await card.query_selector(
        "[data-testid='join-date'], .join-date, [class*='joinDate'], time"
    )
    if date_el:
        date_text = await date_el.inner_text()
        join_date = _parse_date_text(date_text)
    if not join_date:
        # Search full card text for date patterns
        card_text = await card.inner_text()
        join_date = _parse_date_text(card_text)

    return {
        "username": username,
        "display_name": display_name or username,
        "skool_join_date": join_date,
        "profile_url": _normalize_profile_url(href),
    }


async def _scrape_activity_feed(page: Any, session: Any, group_url: str) -> list[dict[str, Any]]:
    """Navigate to the feed and extract recent post authors + dates."""
    activity: dict[str, str] = {}

    feed_url = group_url.rstrip("/") + "/feed"
    logger.info("Navigating to feed: %s", feed_url)
    await page.goto(feed_url, wait_until="domcontentloaded", timeout=30000)
    await session.human_delay(2.0, 3.5)

    try:
        await page.wait_for_load_state("networkidle", timeout=10000)
    except Exception:
        pass

    # Extract post authors and dates
    # Typical Skool feed structure: posts with author link and timestamp
    post_items = await page.query_selector_all(
        "[data-testid='post-item'], .post-item, .feed-post, [class*='postCard'], [class*='feedItem']"
    )

    today = date.today().isoformat()

    for post in post_items:
        try:
            # Author link
            author_link = await post.query_selector("a[href*='/@']")
            if not author_link:
                continue
            href = await author_link.get_attribute("href") or ""
            username = _extract_username_from_href(href)
            if not username:
                continue

            # Timestamp
            time_el = await post.query_selector("time, [datetime], .timestamp, [class*='time']")
            post_date = today  # default to today if we can't parse
            if time_el:
                dt = await time_el.get_attribute("datetime")
                if dt:
                    post_date = dt[:10]  # YYYY-MM-DD
                else:
                    time_text = await time_el.inner_text()
                    parsed = _parse_date_text(time_text)
                    if parsed:
                        post_date = parsed

            # Keep most recent date per user
            if username not in activity or post_date > activity[username]:
                activity[username] = post_date

        except Exception as e:
            logger.debug("Failed to extract activity entry: %s", e)

    return [{"username": u, "last_post_date": d} for u, d in activity.items()]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _extract_username_from_href(href: str) -> str:
    """Extract username from a Skool profile URL like /ai-integrators/@jdoe."""
    match = re.search(r"/@([^/?#]+)", href)
    if match:
        return match.group(1).lower()
    return ""


def _normalize_profile_url(href: str) -> str:
    """Ensure profile URL is absolute."""
    if href.startswith("http"):
        return href
    return f"https://www.skool.com{href}"


def _parse_date_text(text: str) -> str | None:
    """Try to extract a YYYY-MM-DD date from arbitrary text."""
    if not text:
        return None
    # ISO format
    iso = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", text)
    if iso:
        return iso.group(1)
    # US format: May 6, 2026 or May 06, 2026
    months = {
        "january": "01", "february": "02", "march": "03", "april": "04",
        "may": "05", "june": "06", "july": "07", "august": "08",
        "september": "09", "october": "10", "november": "11", "december": "12",
        "jan": "01", "feb": "02", "mar": "03", "apr": "04",
        "jun": "06", "jul": "07", "aug": "08", "sep": "09",
        "oct": "10", "nov": "11", "dec": "12",
    }
    us_match = re.search(r"(\w+)\s+(\d{1,2}),?\s+(\d{4})", text, re.IGNORECASE)
    if us_match:
        month_name, day, year = us_match.groups()
        month = months.get(month_name.lower())
        if month:
            return f"{year}-{month}-{int(day):02d}"
    return None


def _dedupe_members(members: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Remove duplicate usernames, keeping the first occurrence."""
    seen: set[str] = set()
    result = []
    for m in members:
        un = m.get("username", "")
        if un and un not in seen:
            seen.add(un)
            result.append(m)
    return result
