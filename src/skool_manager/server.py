"""
server.py — FastAPI routes for Skool Group Manager.

Ported from SuperAgent's server.py (Skool routes section) and adapted for
standalone use.

Routes:
  GET  /health         — liveness check (no auth required)
  POST /trigger        — manually fire any agent trigger (HMAC-authenticated)
  POST /call-notes     — receive call notes text → write + dispatch engagement
  GET  /status         — last-run status summary per agent + DM counter today

Gap #18 — WEBHOOK_SECRET:
  /trigger and /call-notes require X-Webhook-Secret header matching WEBHOOK_SECRET
  env var. If WEBHOOK_SECRET is not set, auth is DISABLED with a startup warning.
  Never silently allow unauthenticated access in production.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Request / response models
# ---------------------------------------------------------------------------


class TriggerRequest(BaseModel):
    trigger: str
    payload: dict[str, Any] | None = None


class CallNotesRequest(BaseModel):
    text: str


class TriggerResponse(BaseModel):
    status: str
    trigger: str
    result: dict[str, Any] | None = None
    error: str | None = None


# ---------------------------------------------------------------------------
# Auth helper
# ---------------------------------------------------------------------------

def _get_webhook_secret() -> str | None:
    """Return WEBHOOK_SECRET from env, or None if not set."""
    return os.environ.get("WEBHOOK_SECRET", "").strip() or None


def _verify_auth(request: Request) -> None:
    """Verify X-Webhook-Secret header against WEBHOOK_SECRET env var.

    Gap #18: if WEBHOOK_SECRET is not set, auth is disabled (dev mode).
    In production, always set WEBHOOK_SECRET.
    """
    secret = _get_webhook_secret()
    if not secret:
        # Auth disabled — dev mode. Warning logged at startup.
        return

    provided = request.headers.get("X-Webhook-Secret", "")
    if not hmac.compare_digest(provided, secret):
        raise HTTPException(status_code=401, detail="Unauthorized")


# ---------------------------------------------------------------------------
# Route factory — called from main.py to attach routes to the FastAPI app
# ---------------------------------------------------------------------------


def register_routes(app: FastAPI, config: Any) -> None:
    """Attach all routes to the FastAPI app instance.

    Args:
        app: FastAPI application instance
        config: AppConfig — passed to dispatcher
    """
    # Log auth status at startup
    if not _get_webhook_secret():
        logger.warning(
            "server: WEBHOOK_SECRET not set — /trigger and /call-notes are UNAUTHENTICATED. "
            "Set WEBHOOK_SECRET env var before deploying to production."
        )

    @app.get("/health")
    async def health() -> dict[str, Any]:
        """Liveness probe — always returns 200."""
        return {"ok": True, "service": "skool-group-manager"}

    @app.post("/trigger", response_model=TriggerResponse)
    async def trigger(body: TriggerRequest, request: Request) -> TriggerResponse:
        """Manually fire any agent trigger.

        Body: {"trigger": "scrape" | "morning" | "afternoon" | "jap_review" |
               "eod_report" | "resources_check" | "call_notes" | "all",
               "payload": {}}

        Authenticated via X-Webhook-Secret header.
        """
        _verify_auth(request)

        valid_triggers = {
            "scrape", "morning", "afternoon", "jap_review",
            "eod_report", "resources_check", "call_notes", "all",
        }
        if body.trigger not in valid_triggers:
            raise HTTPException(
                status_code=400,
                detail=f"Unknown trigger '{body.trigger}'. Valid: {sorted(valid_triggers)}",
            )

        logger.info("server: /trigger fired — trigger='%s'", body.trigger)

        try:
            from skool_manager.orchestrator.hermes import dispatch
            result = await dispatch(config, body.trigger, payload=body.payload)
            return TriggerResponse(
                status=result.get("status", "unknown"),
                trigger=body.trigger,
                result=result,
            )
        except Exception as e:
            logger.exception("server: /trigger failed — %s", e)
            return TriggerResponse(
                status="failed",
                trigger=body.trigger,
                error=str(e),
            )

    @app.post("/call-notes")
    async def call_notes(body: CallNotesRequest, request: Request) -> dict[str, Any]:
        """Receive call notes text, write to vault, dispatch engagement agent.

        Body: {"text": "Call recap text..."}
        Authenticated via X-Webhook-Secret header.
        """
        _verify_auth(request)

        if not body.text.strip():
            raise HTTPException(status_code=400, detail="text field is required and cannot be empty")

        logger.info("server: /call-notes received — %d chars", len(body.text))

        try:
            from skool_manager.orchestrator.hermes import dispatch
            result = await dispatch(config, "call_notes", payload={"text": body.text})
            return {"status": result.get("status", "unknown"), "result": result}
        except Exception as e:
            logger.exception("server: /call-notes failed — %s", e)
            return {"status": "failed", "error": str(e)}

    @app.get("/status")
    async def status() -> dict[str, Any]:
        """Return last-run status per agent and DM counter for today.

        No auth required — read-only operational view.
        """
        from datetime import date
        today = date.today().isoformat()

        agent_status = _load_agent_statuses(today)
        dm_count = _load_dm_count(today)

        return {
            "date": today,
            "agents": agent_status,
            "dm_counter": dm_count,
            "members_db": _load_members_db_status(config),
        }


# ---------------------------------------------------------------------------
# Status helpers
# ---------------------------------------------------------------------------


def _load_agent_statuses(today: str) -> dict[str, Any]:
    """Read run report files and extract status for each agent."""
    try:
        from skool_manager.vault.reader import run_dir
        import yaml

        d = run_dir(today)
        agents = [
            "scrape-agent", "content-agent", "engagement-agent",
            "recruiting-agent", "jap-agent", "eod-agent", "resources-agent",
        ]
        statuses: dict[str, Any] = {}
        for agent in agents:
            path = d / f"{agent}.md"
            if path.exists():
                try:
                    parsed = yaml.safe_load(path.read_text())
                    if isinstance(parsed, dict):
                        summary = parsed.get("summary", {})
                        statuses[agent] = {
                            "status": summary.get("status", "unknown"),
                            "ran_today": True,
                        }
                    else:
                        statuses[agent] = {"ran_today": True, "status": "unknown"}
                except Exception:
                    statuses[agent] = {"ran_today": True, "status": "parse_error"}
            else:
                statuses[agent] = {"ran_today": False, "status": "not_run"}
        return statuses
    except Exception as e:
        logger.warning("status: failed to load agent statuses — %s", e)
        return {}


def _load_dm_count(today: str) -> dict[str, Any]:
    """Return current DM count for today from dm-sent.txt."""
    try:
        from skool_manager.vault.reader import run_dir

        d = run_dir(today)
        dm_sent_path = d / "dm-sent.txt"
        if dm_sent_path.exists():
            usernames = [u for u in dm_sent_path.read_text().splitlines() if u.strip()]
            return {"count": len(usernames), "date": today}
        return {"count": 0, "date": today}
    except Exception as e:
        logger.warning("status: failed to load DM count — %s", e)
        return {"count": 0, "error": str(e)}


def _load_members_db_status(config: Any) -> dict[str, Any]:
    """Return basic members DB stats."""
    try:
        from skool_manager.vault.reader import load_members_db

        members = load_members_db(config.vault.member_log_path)
        from skool_manager.models import MemberStage
        stage_counts: dict[str, int] = {}
        for m in members:
            s = m.stage if isinstance(m.stage, str) else m.stage
            stage_counts[s] = stage_counts.get(s, 0) + 1

        return {
            "total": len(members),
            "stages": stage_counts,
            "path": config.vault.member_log_path,
        }
    except Exception as e:
        logger.warning("status: failed to load members DB — %s", e)
        return {"total": 0, "error": str(e)}
