"""
agents/content_agent.py — Generate and post content to the Skool group feed.

Schedule:
  - 08:00 daily (morning_burst, concurrent with engagement/recruiting agents)
  - 14:00 + 16:00 daily (afternoon drops, config.content.post_times)
  - Also callable with trigger="morning" | "afternoon" to post one item

Data flow:
  1. Load content history → extract last 10 post titles/topics (Gap #10 dedup)
  2. Optionally fetch Exa news for inspiration (feature: exa_content_research)
  3. Generate post content via LLM (config.content.post_voice)
  4. Post via post-to-feed playbook
  5. Write to content-history.md on success
"""

from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Any

from skool_manager.config import GroupConfig

logger = logging.getLogger(__name__)


async def run(config: GroupConfig, trigger: str = "morning") -> dict[str, Any]:
    """Run content agent: generate + post content.

    Args:
        config: Group configuration
        trigger: "morning" | "afternoon" — affects topic selection
    """
    today = date.today().isoformat()
    logger.info("content_agent starting — %s (trigger=%s)", today, trigger)

    results = {
        "status": "success",
        "posts_made": 0,
        "posts_failed": 0,
        "error": None,
    }

    try:
        # 1. Load content history for dedup (Gap #10)
        recent_titles = await _load_recent_post_titles(config, limit=10)
        logger.debug("content_agent: %d recent post titles loaded for dedup", len(recent_titles))

        # 2. Optionally fetch Exa news for inspiration
        news_context = ""
        if config.features.exa_content_research:
            news_context = await _fetch_news_context(config)
            if news_context:
                logger.debug("content_agent: Exa news context loaded (%d chars)", len(news_context))

        # 3. Generate and post content
        post_result = await _generate_and_post(
            config=config,
            trigger=trigger,
            today=today,
            recent_titles=recent_titles,
            news_context=news_context,
        )

        if post_result["status"] == "success":
            results["posts_made"] += 1
            # 5. Write to content history
            await _record_post_history(config, today, post_result)
        else:
            results["posts_failed"] += 1
            logger.warning(
                "content_agent: post failed — %s", post_result.get("error")
            )

        if results["posts_failed"] > 0 and results["posts_made"] == 0:
            results["status"] = "partial" if results["posts_made"] > 0 else "failed"

        logger.info(
            "content_agent complete: posted=%d failed=%d",
            results["posts_made"], results["posts_failed"],
        )
        return results

    except Exception as e:
        logger.exception("content_agent failed: %s", e)
        results["status"] = "failed"
        results["error"] = str(e)
        return results


async def _generate_and_post(
    config: GroupConfig,
    trigger: str,
    today: str,
    recent_titles: list[str],
    news_context: str,
) -> dict[str, Any]:
    """Generate post content and send to Skool feed."""
    from skool_manager.browser.session import run_playbook_exclusive

    # Generate message text
    post_data = await _generate_post_content(
        config=config,
        trigger=trigger,
        recent_titles=recent_titles,
        news_context=news_context,
    )
    if not post_data:
        return {"status": "failed", "error": "LLM returned empty post content"}

    context = {
        "group_url": config.group.skool_url,
        "slack_webhook_url": config.operator.slack_webhook_url,
        "aggressive": False,
        "post_title": post_data.get("title", ""),
        "post_body": post_data.get("body", ""),
        "post_category": post_data.get("category", ""),
    }

    result = await run_playbook_exclusive("post-to-feed", context)

    if result.get("status") == "success":
        result["post_title"] = post_data.get("title", "")
        result["post_body"] = post_data.get("body", "")

    return result


async def _generate_post_content(
    config: GroupConfig,
    trigger: str,
    recent_titles: list[str],
    news_context: str,
) -> dict[str, str] | None:
    """Generate post content via LLM.

    Returns dict with "title", "body", "category" keys, or None on failure.
    """
    from skool_manager.tools.model_client import complete_with_system

    # Build system prompt from config.content.post_voice
    system = config.content.post_voice or (
        f"You are {config.operator.brand_name}, operator of {config.group.name}. "
        f"Voice: {config.content.tone}. "
        "Write engaging Skool community posts that provide real value to members."
    )

    # Select topic based on trigger
    topics = config.content.post_topics or ["community update", "tips and insights", "member spotlight"]
    if trigger == "morning":
        topic_hint = topics[0] if topics else "community update"
    elif trigger == "afternoon":
        # Rotate through topics for afternoon drops
        topic_hint = topics[1] if len(topics) > 1 else topics[0]
    else:
        topic_hint = topics[0]

    # Dedup instruction (Gap #10)
    dedup_section = ""
    if recent_titles:
        titles_list = "\n".join(f"- {t}" for t in recent_titles[:10])
        dedup_section = (
            f"\n\nDo NOT repeat or closely paraphrase these recent post topics:\n{titles_list}"
        )

    # News context for inspiration
    news_section = ""
    if news_context:
        news_section = f"\n\nFor inspiration, here are recent relevant news items:\n{news_context[:1000]}"

    prompt = (
        f"Write a Skool group post for {config.group.name}.\n"
        f"Topic focus: {topic_hint}\n"
        f"Group description: {getattr(config.group, 'description', '') or 'a professional community'}\n"
        "Format your response as:\n"
        "TITLE: [post title]\n"
        "BODY: [post body — 150-300 words, no hashtags, strong CTA at end]\n"
        f"{dedup_section}"
        f"{news_section}"
    )

    try:
        raw = await complete_with_system(system=system, prompt=prompt, max_tokens=500)
        if not raw:
            return None
        return _parse_post_response(raw)
    except Exception as e:
        logger.error("LLM content generation failed: %s", e)
        return None


def _parse_post_response(raw: str) -> dict[str, str]:
    """Parse LLM response into title + body dict."""
    title = ""
    body = ""

    lines = raw.strip().splitlines()
    in_body = False

    for line in lines:
        if line.upper().startswith("TITLE:"):
            title = line[6:].strip()
        elif line.upper().startswith("BODY:"):
            body = line[5:].strip()
            in_body = True
        elif in_body:
            # Continuation of body text
            body += "\n" + line

    # Fallback: if no TITLE/BODY markers, use first line as title, rest as body
    if not title and not body and lines:
        title = lines[0].strip()
        body = "\n".join(lines[1:]).strip()

    return {
        "title": title,
        "body": body.strip(),
        "category": "",  # Skool uses categories; leave blank to use group default
    }


async def _load_recent_post_titles(config: GroupConfig, limit: int = 10) -> list[str]:
    """Load recent post titles from content history for dedup."""
    from skool_manager.vault.reader import load_content_history

    try:
        # load_content_history returns list[str] — already just the title strings
        return load_content_history(config.vault.content_log_path, limit=limit)
    except Exception as e:
        logger.warning("Could not load content history for dedup: %s", e)
        return []


async def _fetch_news_context(config: GroupConfig) -> str:
    """Fetch recent relevant news via Exa for content inspiration."""
    from skool_manager.tools.exa_client import search_recent_content

    # Build query from group's post topics
    topics = config.content.post_topics or []
    query = " ".join(topics[:2]) if topics else config.group.name

    try:
        results = await search_recent_content(query=query, num_results=3, days_back=7)
        snippets = []
        for r in results:
            title = r.get("title", "")
            snippet = r.get("summary") or r.get("snippet") or r.get("text", "")[:200]
            if title:
                snippets.append(f"- {title}: {snippet}")
        return "\n".join(snippets)
    except Exception as e:
        logger.warning("Exa news fetch failed (non-fatal): %s", e)
        return ""


async def _record_post_history(
    config: GroupConfig,
    today: str,
    post_result: dict[str, Any],
) -> None:
    """Append successful post to content-history.md."""
    from skool_manager.vault.writer import append_content_history

    title = post_result.get("post_title", "")

    try:
        # append_content_history(title, content_log_path, post_date=None)
        append_content_history(title, config.vault.content_log_path, post_date=today)
        logger.debug("content history updated: %s", title)
    except Exception as e:
        # Non-fatal — post was successful, history write failure is recoverable
        logger.warning("Failed to write content history (non-fatal): %s", e)
