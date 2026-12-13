"""Program entry point.

Runs three coroutines concurrently inside a single asyncio event loop:

1. **Schema bootstrap** — once, before anything else.
2. **Ingest loop** — either AISStream client or mock feeder.
3. **Uvicorn server** — FastAPI app on ``settings.host:settings.port``.

We launch uvicorn programmatically (rather than ``uvicorn.run``) so that we
share one event loop with the ingest task and the shared in-memory broadcaster.
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
from contextlib import suppress
from logging.handlers import RotatingFileHandler

import uvicorn

from . import db, raw_archive
from .anomalies import run_anomaly_runner
from .api import broadcaster, create_app
from .config import settings
from .evidence import run_evidence_writer
from .gfw_poller import run_gfw_poller
from .ingest import run_ingest

LOG_MAX_BYTES = 50 * 1024 * 1024
LOG_BACKUPS = 3


def _setup_logging() -> None:
    """Log to stderr, or to a size-capped rotating file when LOG_FILE is set.

    When LOG_FILE is set (e.g., under a service manager), logs rotate at
    50 MB (at most 4 x 50 MB) so a long outage cannot fill the disk.
    """
    fmt = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"
    log_file = os.getenv("LOG_FILE")
    if log_file:
        handler: logging.Handler = RotatingFileHandler(
            log_file, maxBytes=LOG_MAX_BYTES, backupCount=LOG_BACKUPS, encoding="utf-8"
        )
        handler.setFormatter(logging.Formatter(fmt))
        logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    else:
        logging.basicConfig(level=logging.INFO, format=fmt)


async def _serve() -> None:
    """Initialise DB, start ingest, then run uvicorn until cancelled."""
    _setup_logging()
    logger = logging.getLogger("ship_tracker")

    logger.info(
        "Starting ship-tracker (mock_ais=%s, host=%s, port=%s)",
        settings.mock_ais,
        settings.host,
        settings.port,
    )

    await db.init_schema()

    app = create_app()
    config = uvicorn.Config(
        app=app,
        host=settings.host,
        port=settings.port,
        log_level="info",
        log_config=None,  # use the root handlers above (rotating file when LOG_FILE is set)
        loop="asyncio",
        lifespan="on",
    )
    server = uvicorn.Server(config)

    async with asyncio.TaskGroup() as tg:
        ingest_task = tg.create_task(run_ingest(broadcaster), name="ingest")
        server_task = tg.create_task(server.serve(), name="uvicorn")
        anomaly_task = tg.create_task(run_anomaly_runner(db.get_pool()), name="anomaly-runner")

        gfw_task = tg.create_task(run_gfw_poller(db.get_pool()), name="gfw-poller")

        evidence_task = tg.create_task(run_evidence_writer(db.get_pool()), name="evidence-writer")

        stop_event = asyncio.Event()

        def _on_signal() -> None:
            logger.info("Received shutdown signal, stopping…")
            server.should_exit = True
            stop_event.set()

        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            with suppress(NotImplementedError):
                loop.add_signal_handler(sig, _on_signal)

        await server_task
        ingest_task.cancel()
        anomaly_task.cancel()
        gfw_task.cancel()
        evidence_task.cancel()

    raw_archive.close_all()
    await db.close_pool()


def main() -> None:
    with suppress(KeyboardInterrupt):
        asyncio.run(_serve())


if __name__ == "__main__":
    main()
