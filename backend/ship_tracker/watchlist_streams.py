"""Global static-identity discovery plus positions for runtime-resolved MMSIs.

Runs alongside the regional stream in the same process (three sockets total).
Unknown MMSIs are never guessed from names or source-list snapshots.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time

import websockets

from . import db, health, raw_archive
from .config import BOXES, WATCHLIST, settings

logger = logging.getLogger(__name__)
WORLD = [[[-90.0, -180.0], [90.0, 180.0]]]


def in_configured_area(msg) -> bool:
    body = msg.get("Message", {}).get("PositionReport", {})
    lat, lon = body.get("Latitude"), body.get("Longitude")
    if lat is None or lon is None:
        return False
    return any(
        b["min_lat"] <= lat <= b["max_lat"] and b["min_lon"] <= lon <= b["max_lon"]
        for b in BOXES.values()
    )


def subscription(mmsis=None):
    result = {
        "APIKey": settings.aisstream_api_key,
        "BoundingBoxes": WORLD,
        "FilterMessageTypes": ["ShipStaticData"] if mmsis is None else ["PositionReport"],
    }
    if mmsis is not None:
        if not mmsis or len(mmsis) > 200:
            raise ValueError("Global position subscriptions need 1..200 resolved MMSIs")
        result["FiltersShipMMSI"] = [str(m) for m in sorted(mmsis)]
    return result


async def resolved_mmsis():
    pool = await db.init_pool()
    rows = await pool.fetch(
        """SELECT current_mmsi FROM vessel_identities
        WHERE imo=ANY($1::bigint[]) AND current_mmsi IS NOT NULL""",
        [v.imo for v in WATCHLIST.vessels],
    )
    return {r["current_mmsi"] for r in rows}


async def run_watchlist_streams(broadcaster):
    from .ingest import AISSTREAM_URL, _handle_aisstream_message

    wanted = {v.imo for v in WATCHLIST.vessels}
    if not wanted:
        return

    async def stream(discovery):
        backoff = 1
        while True:
            await health.wait_until_up()
            try:
                current = await resolved_mmsis()
                if not discovery and not current:
                    await asyncio.sleep(5)
                    continue
                async with websockets.connect(
                    AISSTREAM_URL, ping_interval=20, compression="deflate"
                ) as ws:
                    await ws.send(json.dumps(subscription(None if discovery else current)))
                    logger.info(
                        "Global watchlist %s connected",
                        "identity discovery" if discovery else "positions",
                    )
                    refresh_at = time.monotonic() + 5
                    while True:
                        if time.monotonic() >= refresh_at:
                            updated = await resolved_mmsis()
                            if not discovery and updated != current:
                                if not updated:
                                    break
                                await ws.send(json.dumps(subscription(updated)))
                            current = updated
                            refresh_at = time.monotonic() + 5
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=5)
                        except TimeoutError:
                            continue
                        raw_archive.save(raw, "discovery" if discovery else "watchlist")
                        msg = json.loads(raw)
                        if msg.get("error") or msg.get("Error"):
                            raise RuntimeError("AISStream rejected global subscription")
                        if msg.get("MessageType") == "SubscriptionConfirmation":
                            backoff = 1
                            continue
                        if discovery:
                            static = msg.get("Message", {}).get("ShipStaticData", {})
                            try:
                                imo = int(static.get("ImoNumber") or 0)
                                mmsi = int(msg.get("MetaData", {}).get("MMSI") or 0)
                            except (ValueError, TypeError):
                                continue
                            if imo not in wanted and mmsi not in current:
                                continue
                        elif in_configured_area(msg):
                            continue  # The regional socket already stores these positions.
                        await _handle_aisstream_message(msg, broadcaster)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if health.is_connection_error(exc) and not isinstance(exc, websockets.WebSocketException):
                    health.mark_down(exc)
                    await health.wait_until_up()
                    backoff = 1
                    continue
                logger.exception("Global watchlist stream failed; reconnecting")
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 30)

    async with asyncio.TaskGroup() as tasks:
        tasks.create_task(stream(True))
        tasks.create_task(stream(False))
