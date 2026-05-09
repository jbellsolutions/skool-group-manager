"""
tools/slack_client.py — Slack webhook notification client.

Sends formatted messages to the operator's Slack channel.
Webhook URL comes from config.operator.slack_webhook_url (resolved from env).

Usage:
    from skool_manager.tools.slack_client import post_message, post_eod_report

    await post_message(webhook_url, "Scrape complete: 247 members found.")
    await post_eod_report(webhook_url, report_text, eod_format="xander-checklist")
"""

from __future__ import annotations

import json
import logging

import httpx

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Core send
# ---------------------------------------------------------------------------


async def post_message(
    webhook_url: str,
    text: str,
    blocks: list[dict] | None = None,
) -> bool:
    """POST a message to a Slack webhook. Returns True on success.

    Silently logs on failure (never raises — Slack notifications are non-critical).
    """
    if not webhook_url:
        logger.warning("Slack webhook URL not configured — skipping notification")
        return False

    payload: dict = {"text": text}
    if blocks:
        payload["blocks"] = blocks

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                webhook_url,
                content=json.dumps(payload),
                headers={"Content-Type": "application/json"},
            )
            if resp.status_code == 200 and resp.text == "ok":
                return True
            logger.warning(
                "Slack webhook returned %s: %s", resp.status_code, resp.text[:200]
            )
            return False
    except httpx.RequestError as e:
        logger.error("Failed to post to Slack: %s", e)
        return False


# ---------------------------------------------------------------------------
# EOD report formatting
# ---------------------------------------------------------------------------


async def post_eod_report(
    webhook_url: str,
    report_text: str,
    eod_format: str = "xander-checklist",
) -> bool:
    """Post the end-of-day report to Slack, formatted by eod_format setting."""
    if eod_format == "xander-checklist":
        formatted = _format_xander_checklist(report_text)
    elif eod_format == "table":
        formatted = _format_table(report_text)
    else:
        # "summary" or unknown — send as-is
        formatted = report_text

    return await post_message(webhook_url, formatted)


def _format_xander_checklist(report_text: str) -> str:
    """Format report as Xander's daily ops checklist style.

    Converts sections to emoji-prefixed Slack blocks.
    Preserves the raw text with checkbox-style formatting.
    """
    lines = report_text.splitlines()
    formatted_lines = []
    for line in lines:
        stripped = line.strip()
        if not stripped:
            formatted_lines.append("")
            continue
        # Convert markdown headers to bold Slack formatting
        if stripped.startswith("## "):
            formatted_lines.append(f"\n*{stripped[3:]}*")
        elif stripped.startswith("# "):
            formatted_lines.append(f"\n*{stripped[2:]}*")
        elif stripped.startswith("- ") or stripped.startswith("* "):
            formatted_lines.append(f"  • {stripped[2:]}")
        elif stripped.startswith("✓ ") or stripped.startswith("✗ "):
            formatted_lines.append(f"  {stripped}")
        else:
            formatted_lines.append(stripped)
    return "\n".join(formatted_lines)


def _format_table(report_text: str) -> str:
    """Format report as a compact table (simple pass-through for now)."""
    return report_text


# ---------------------------------------------------------------------------
# Alert shortcuts
# ---------------------------------------------------------------------------


async def post_auth_failure_alert(webhook_url: str, failure_count: int) -> bool:
    """Post an auth failure alert — called when consecutive failures hit 3."""
    text = (
        f":rotating_light: *SKOOL AUTH FAILURE ALERT* :rotating_light:\n"
        f"Consecutive login failures: *{failure_count}*\n"
        "All browser agents have been halted. Manual login required.\n"
        "To resume: fix credentials, reset vault/runs/auth-failures.txt to 0, "
        "then restart the service."
    )
    return await post_message(webhook_url, text)


async def post_pending_action_alert(
    webhook_url: str,
    action_type: str,
    agent: str,
    message: str,
) -> bool:
    """Post a pending action alert requiring human intervention."""
    text = (
        f":warning: *Action Required — {action_type}* (from {agent})\n"
        f"{message}"
    )
    return await post_message(webhook_url, text)
