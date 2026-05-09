"""
agents/resources_agent.py — HTTP health-check on configured resource links.

Schedule: 06:00 Monday (config.schedule.cron.resources_check)
Feature flag: features.resource_health_check

Data flow:
  1. Load config.resources.links
  2. HTTP GET each URL with redirect following
  3. Detect broken links (4xx/5xx) AND Skool login redirects (Gap #7)
  4. For broken links: write PendingAction to vault (NEVER auto-edit content)
  5. Post Slack summary if any broken links found
  6. Write resources-agent.md run report

Gap #7 fix — Skool login redirect detection:
  httpx follows redirects → response.url may differ from original URL.
  For Skool URLs: if response.url contains "skool.com/login" or "skool.com/sign-in",
  the resource requires auth → mark as broken (needs_auth_check).
  For non-Skool URLs: standard HTTP status check.
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any

from skool_manager.config import GroupConfig

logger = logging.getLogger(__name__)


async def run(config: GroupConfig) -> dict[str, Any]:
    """Run resources agent: HTTP health-check on all configured links."""
    today = date.today().isoformat()
    logger.info("resources_agent starting — %s", today)

    results = {
        "status": "success",
        "total_checked": 0,
        "broken": [],
        "healthy": [],
        "pending_actions": [],
        "error": None,
    }

    if not config.features.resource_health_check:
        logger.info("resources_agent: feature disabled — skipping")
        results["status"] = "skipped"
        return results

    links = getattr(config.resources, "links", None) or []
    if not links:
        logger.info("resources_agent: no resource links configured — nothing to check")
        return results

    try:
        results["total_checked"] = len(links)
        group_domain = _extract_domain(config.group.skool_url)

        # Check all links concurrently
        import asyncio
        check_tasks = [
            _check_link(link, group_domain=group_domain)
            for link in links
        ]
        check_results = await asyncio.gather(*check_tasks, return_exceptions=True)

        for link, result in zip(links, check_results):
            if isinstance(result, Exception):
                # Network error → treat as broken
                broken_entry = {
                    "label": link.get("label", ""),
                    "url": link.get("url", ""),
                    "reason": f"network_error: {str(result)[:100]}",
                }
                results["broken"].append(broken_entry)
            elif result["status"] == "healthy":
                results["healthy"].append({
                    "label": link.get("label", ""),
                    "url": link.get("url", ""),
                })
            else:
                results["broken"].append({
                    "label": link.get("label", ""),
                    "url": link.get("url", ""),
                    "reason": result.get("reason", "unknown"),
                    "http_status": result.get("http_status"),
                })

        # Write PendingAction for each broken link (NEVER auto-edit)
        for broken in results["broken"]:
            pending = _create_pending_action(broken, today)
            results["pending_actions"].append(pending)
            logger.warning(
                "resources_agent: broken link — %s (%s): %s",
                broken["label"], broken["url"], broken["reason"],
            )

        if results["pending_actions"]:
            _write_pending_actions(results["pending_actions"], today)

        # Post Slack summary if any broken links
        if results["broken"]:
            await _post_slack_alert(config, results)

        # Write run report
        _write_resources_report(today, results)

        logger.info(
            "resources_agent complete: checked=%d healthy=%d broken=%d",
            results["total_checked"], len(results["healthy"]), len(results["broken"]),
        )
        return results

    except Exception as e:
        logger.exception("resources_agent failed: %s", e)
        results["status"] = "failed"
        results["error"] = str(e)
        return results


async def _check_link(link: dict[str, Any], group_domain: str) -> dict[str, Any]:
    """Check a single resource link for health.

    Gap #7: Detect Skool login redirects as broken for Skool-domain URLs.
    """
    import httpx

    url = link.get("url", "")
    label = link.get("label", "unknown")

    if not url:
        return {"status": "broken", "reason": "empty_url"}

    is_skool_url = group_domain and group_domain in url

    try:
        async with httpx.AsyncClient(
            follow_redirects=True,
            timeout=15.0,
            headers={"User-Agent": "Mozilla/5.0 (compatible; HealthChecker/1.0)"},
        ) as client:
            resp = await client.get(url)

        final_url = str(resp.url)
        status_code = resp.status_code

        # Gap #7: Skool auth redirect detection
        if is_skool_url:
            login_indicators = [
                "skool.com/login",
                "skool.com/sign-in",
                "skool.com/signup",
                "/login?",
                "/sign-in?",
            ]
            for indicator in login_indicators:
                if indicator in final_url.lower():
                    return {
                        "status": "broken",
                        "reason": "needs_auth_check",
                        "final_url": final_url,
                        "http_status": status_code,
                    }

            # Also check if we ended up on a generic Skool page (resource not found)
            if final_url.rstrip("/") in (
                "https://www.skool.com",
                "https://skool.com",
                f"https://www.skool.com/{group_domain.split('.')[0]}",
            ):
                return {
                    "status": "broken",
                    "reason": "redirected_to_homepage",
                    "final_url": final_url,
                    "http_status": status_code,
                }

        # Standard HTTP status check for all URLs
        if status_code >= 400:
            return {
                "status": "broken",
                "reason": f"http_{status_code}",
                "http_status": status_code,
            }

        return {"status": "healthy", "http_status": status_code}

    except httpx.TimeoutException:
        return {"status": "broken", "reason": "timeout"}
    except httpx.ConnectError as e:
        return {"status": "broken", "reason": f"connection_error: {str(e)[:80]}"}
    except Exception as e:
        return {"status": "broken", "reason": f"error: {str(e)[:80]}"}


def _extract_domain(skool_url: str) -> str:
    """Extract domain from skool group URL (e.g. 'skool.com' from the URL)."""
    import re
    match = re.search(r"(skool\.com)", skool_url, re.IGNORECASE)
    return match.group(1) if match else ""


def _create_pending_action(broken: dict[str, Any], today: str) -> dict[str, Any]:
    """Create a PendingAction dict for a broken resource link.

    CONSTRAINT: Never auto-edit classroom content. Only create PendingAction.
    """
    return {
        "date": today,
        "type": "broken_resource_link",
        "label": broken.get("label", ""),
        "url": broken.get("url", ""),
        "reason": broken.get("reason", "unknown"),
        "http_status": broken.get("http_status"),
        "action_required": "Manual review required — verify link is still valid and update if needed",
        "agent": "resources-agent",
    }


def _write_pending_actions(pending_actions: list[dict[str, Any]], today: str) -> None:
    """Write pending actions to vault for operator review."""
    from skool_manager.vault.reader import run_dir
    import yaml

    d = run_dir(today)
    d.mkdir(parents=True, exist_ok=True)
    path = d / "pending-actions.md"

    existing = []
    if path.exists():
        try:
            parsed = yaml.safe_load(path.read_text())
            if isinstance(parsed, dict):
                existing = parsed.get("pending_actions", []) or []
        except Exception:
            pass

    all_actions = existing + pending_actions
    content = yaml.dump({"pending_actions": all_actions}, default_flow_style=False, sort_keys=False)
    path.write_text(content)
    logger.info("resources_agent: wrote %d pending actions to %s", len(pending_actions), path)


async def _post_slack_alert(config: GroupConfig, results: dict[str, Any]) -> None:
    """Post Slack alert for broken resource links."""
    from skool_manager.tools.slack_client import post_message

    webhook_url = config.operator.slack_webhook_url
    if not webhook_url:
        return

    broken_lines = [
        f"  • {b['label']}: {b['url']} — {b['reason']}"
        for b in results["broken"]
    ]

    message = (
        f"⚠️ *Resource Health Check — {date.today().isoformat()}*\n"
        f"{len(results['broken'])} broken link(s) detected:\n"
        + "\n".join(broken_lines)
        + "\n\nAction required: Review and update these links manually. "
        "Pending actions logged to vault/runs."
    )

    try:
        await post_message(webhook_url=webhook_url, text=message)
    except Exception as e:
        logger.error("resources_agent: Slack alert failed — %s", e)


def _write_resources_report(today: str, results: dict[str, Any]) -> None:
    """Write resources-agent run report."""
    from skool_manager.vault.writer import write_run_file
    import yaml

    healthy_lines = [
        f"  - label: \"{h['label']}\"\n    url: {h['url']}"
        for h in results["healthy"]
    ]
    broken_lines = [
        f"  - label: \"{b['label']}\"\n    url: {b['url']}\n    reason: {b['reason']}"
        for b in results["broken"]
    ]

    content = f"""# Resources Agent — {today}
# Writer: resources-agent

summary:
  total_checked: {results["total_checked"]}
  healthy_count: {len(results["healthy"])}
  broken_count: {len(results["broken"])}
  pending_actions: {len(results["pending_actions"])}
  status: {results["status"]}

healthy:
{chr(10).join(healthy_lines) if healthy_lines else "  # all links broken or none checked"}

broken:
{chr(10).join(broken_lines) if broken_lines else "  # none"}
"""

    write_run_file("resources-agent", content, run_date=today)
    logger.debug("resources-agent report written for %s", today)
