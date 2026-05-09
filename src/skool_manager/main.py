"""
main.py — Application entrypoint for Skool Group Manager.

Startup sequence:
  1. Load + validate config from config.yaml
  2. Log auth warnings (Gap #18)
  3. Create FastAPI app with lifespan context manager (Gap #6)
  4. Register API routes
  5. Start AsyncIOScheduler in lifespan startup
  6. Serve via uvicorn

Gap #6 — lifespan context manager:
  Uses @asynccontextmanager lifespan, not deprecated @app.on_event("startup").
  Ensures Railway container SIGTERM gracefully shuts down the scheduler
  without interrupting mid-run jobs where possible.

Gap #14 / #15 — Lock initialization:
  asyncio.Lock instances (DM sent lock, browser lock) must be created inside
  a running event loop. They are initialized here in the lifespan startup block
  and injected into dm_counter and browser/session modules.

Usage:
  uv run uvicorn skool_manager.main:app --host 0.0.0.0 --port 8080
"""

from __future__ import annotations

import logging
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncGenerator

from fastapi import FastAPI

logger = logging.getLogger(__name__)


def _setup_logging() -> None:
    """Configure logging for the application."""
    level = os.environ.get("LOG_LEVEL", "INFO").upper()
    logging.basicConfig(
        level=getattr(logging, level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s — %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S",
    )


def _load_config():
    """Load and validate application config from config.yaml.

    Searches for config.yaml in the working directory, then the project root.
    Exits with error code 1 if config is invalid.
    """
    from skool_manager.config import load_config, validate_config

    # Try working directory first, then common locations
    search_paths = [
        Path("config.yaml"),
        Path(__file__).parent.parent.parent / "config.yaml",  # project root
    ]

    config_path = None
    for p in search_paths:
        if p.exists():
            config_path = str(p)
            break

    if not config_path:
        logger.error(
            "main: config.yaml not found. Searched: %s",
            [str(p) for p in search_paths],
        )
        sys.exit(1)

    logger.info("main: loading config from %s", config_path)
    config = load_config(config_path)

    errors = validate_config(config)
    if errors:
        logger.error("main: config validation failed:")
        for err in errors:
            logger.error("  - %s", err)
        sys.exit(1)

    logger.info("main: config loaded — group='%s' slug='%s'", config.group.name, config.group.slug)
    return config


def _init_locks() -> None:
    """Initialize asyncio.Lock singletons inside the running event loop.

    Gap #14: dm_counter lock must be created inside the event loop.
    Gap #15: browser session lock must be created inside the event loop.
    Both modules expose a lazy-init function for this purpose.
    """
    try:
        from skool_manager.tools.dm_counter import initialize_lock
        initialize_lock()
        logger.debug("main: DM sent lock initialized")
    except Exception as e:
        logger.warning("main: failed to init DM lock — %s", e)

    try:
        from skool_manager.browser.session import initialize_browser_lock
        initialize_browser_lock()
        logger.debug("main: browser session lock initialized")
    except Exception as e:
        logger.warning("main: failed to init browser lock — %s", e)


def create_app() -> FastAPI:
    """Create the FastAPI application with all routes and lifecycle hooks."""
    _setup_logging()
    config = _load_config()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
        """Manage scheduler lifecycle within the running event loop.

        Gap #6: lifespan replaces deprecated @app.on_event("startup"/"shutdown").
        AsyncIOScheduler runs in the same event loop as FastAPI — no thread handoff.
        """
        # Startup
        _init_locks()

        from skool_manager.scheduler import create_scheduler
        scheduler = create_scheduler(config)
        scheduler.start()
        logger.info(
            "main: scheduler started — %d jobs registered (timezone: %s)",
            len(scheduler.get_jobs()),
            config.schedule.timezone,
        )

        yield  # Application runs here

        # Shutdown
        scheduler.shutdown(wait=False)
        logger.info("main: scheduler shut down")

    app = FastAPI(
        title="Skool Group Manager",
        description="Automated Skool community management — content, engagement, recruiting, JAP.",
        version="1.0.0",
        lifespan=lifespan,
    )

    from skool_manager.server import register_routes
    register_routes(app, config)

    return app


# Module-level app instance for uvicorn
app = create_app()
