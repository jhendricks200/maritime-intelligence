"""Serve only the REST/WebSocket API: no AIS ingest, GFW poller or evidence writer.

This is the PRIVATE research API. It includes every lead, background traffic
and the shared review-decision log, so it only binds to loopback. The public
demo uses ``ship_tracker.public_api`` instead.

Example local usage:

    DATABASE_URL=postgresql://shiptracker:shiptracker@127.0.0.1:5433/shiptracker \\
        uv run python -m ship_tracker.api_only --port 8012
"""

from __future__ import annotations

import argparse
import asyncio
import ipaddress
import logging

import uvicorn

from . import db
from .api import create_app
from .leads import data_problems
from .leads import router as leads_router

LOOPBACK_NAMES = {"localhost"}


def is_loopback(host: str) -> bool:
    if host in LOOPBACK_NAMES:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


async def _main(host: str, port: int) -> None:
    await db.init_pool()
    try:
        app = create_app()
        app.include_router(leads_router)
        server = uvicorn.Server(uvicorn.Config(app, host=host, port=port, log_level="info"))
        await server.serve()
    finally:
        await db.close_pool()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8012)
    args = parser.parse_args()
    if not is_loopback(args.host):
        parser.error(
            f"refusing to bind the private API to {args.host}: it exposes every lead and the "
            "shared decision log. Use ship_tracker.public_api for anything visitors can reach."
        )
    logging.basicConfig(level=logging.INFO)
    for p in data_problems():
        logging.getLogger(__name__).warning("%s", p)
    asyncio.run(_main(args.host, args.port))


if __name__ == "__main__":
    main()
