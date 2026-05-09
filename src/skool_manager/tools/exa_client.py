"""
tools/exa_client.py — Exa content research client.

Feature-flagged: only active when config.features.exa_content_research is True.
Requires EXA_API_KEY environment variable.

Used by content_agent.py to find relevant AI/industry news for post inspiration.

Usage:
    from skool_manager.tools.exa_client import search_recent_content

    results = await search_recent_content(
        query="AI productivity tools for job seekers",
        num_results=5,
    )
    for r in results:
        print(r["title"], r["url"], r["summary"])
"""

from __future__ import annotations

import logging
import os
from typing import Any

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Exa search
# ---------------------------------------------------------------------------


async def search_recent_content(
    query: str,
    num_results: int = 5,
    days_back: int = 7,
) -> list[dict[str, Any]]:
    """Search Exa for recent content matching the query.

    Returns list of {title, url, summary, published_date} dicts.
    Returns empty list if EXA_API_KEY not set or on any error.

    Feature flag check is the caller's responsibility — this function
    will simply return [] if the key is missing.
    """
    api_key = os.environ.get("EXA_API_KEY")
    if not api_key:
        logger.debug("EXA_API_KEY not set — skipping Exa search")
        return []

    try:
        import httpx
        from datetime import date, timedelta

        start_date = (date.today() - timedelta(days=days_back)).isoformat()

        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                "https://api.exa.ai/search",
                headers={
                    "x-api-key": api_key,
                    "Content-Type": "application/json",
                },
                json={
                    "query": query,
                    "numResults": num_results,
                    "startPublishedDate": f"{start_date}T00:00:00.000Z",
                    "useAutoprompt": True,
                    "contents": {
                        "summary": {"numSentences": 3},
                    },
                },
            )

            if resp.status_code != 200:
                logger.warning("Exa API returned %s: %s", resp.status_code, resp.text[:200])
                return []

            data = resp.json()
            results = []
            for item in data.get("results", []):
                results.append({
                    "title": item.get("title", ""),
                    "url": item.get("url", ""),
                    "summary": item.get("summary", ""),
                    "published_date": item.get("publishedDate", ""),
                    "author": item.get("author", ""),
                })
            return results

    except Exception as e:
        logger.error("Exa search failed: %s", e)
        return []


async def search_social_leads(
    query: str,
    num_results: int = 10,
) -> list[dict[str, Any]]:
    """Search Exa for social/community leads (warm recruiting targets).

    Returns profiles/posts matching the query — used by recruiting_agent.py
    when config.features.cold_recruiting is True.
    """
    api_key = os.environ.get("EXA_API_KEY")
    if not api_key:
        return []

    try:
        import httpx

        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                "https://api.exa.ai/search",
                headers={
                    "x-api-key": api_key,
                    "Content-Type": "application/json",
                },
                json={
                    "query": query,
                    "numResults": num_results,
                    "useAutoprompt": True,
                    "category": "personal site",
                },
            )

            if resp.status_code != 200:
                return []

            data = resp.json()
            return [
                {
                    "title": item.get("title", ""),
                    "url": item.get("url", ""),
                    "text": item.get("text", "")[:500],
                }
                for item in data.get("results", [])
            ]
    except Exception as e:
        logger.error("Exa social search failed: %s", e)
        return []
