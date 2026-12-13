"""FastAPI app: REST endpoints + WebSocket fanout for live positions."""

from __future__ import annotations

import asyncio
import json
import logging
from contextlib import suppress
from datetime import UTC, datetime
from typing import Any

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from . import db
from .config import BOXES, HORMUZ_BBOX, WATCHLIST
from .models import Vessel, VesselDetail, WSMessage

logger = logging.getLogger(__name__)


# --- In-memory broadcaster --------------------------------------------------


class Broadcaster:
    """Simple in-memory fan-out of ``Vessel`` positions to WebSocket subscribers.

    Each subscriber owns an ``asyncio.Queue`` that we push onto. The queue is
    bounded so a slow client can't exhaust memory — overflow drops the oldest
    item. A per-subscriber optional bbox lets clients filter to a rectangle
    other than the default Hormuz box.
    """

    def __init__(self, max_queue: int = 200) -> None:
        self._max_queue = max_queue
        self._subscribers: dict[int, _Subscriber] = {}
        self._next_id = 0
        self._lock = asyncio.Lock()

    async def subscribe(self, bbox: tuple[float, float, float, float] | None = None) -> _Subscriber:
        async with self._lock:
            sub_id = self._next_id
            self._next_id += 1
            sub = _Subscriber(
                id=sub_id,
                queue=asyncio.Queue(maxsize=self._max_queue),
                bbox=bbox,
            )
            self._subscribers[sub_id] = sub
            logger.debug("WS subscriber %d attached (bbox=%s)", sub_id, bbox)
            return sub

    async def unsubscribe(self, sub: _Subscriber) -> None:
        async with self._lock:
            self._subscribers.pop(sub.id, None)
            logger.debug("WS subscriber %d detached", sub.id)

    async def publish(self, vessel: Vessel) -> None:
        if not self._subscribers:
            return
        async with self._lock:
            subs = list(self._subscribers.values())
        for sub in subs:
            if not sub.matches(vessel):
                continue
            try:
                sub.queue.put_nowait(vessel)
            except asyncio.QueueFull:
                # Drop the oldest entry and retry once, so slow clients see
                # only the most recent positions rather than stale history.
                with suppress(asyncio.QueueEmpty):
                    sub.queue.get_nowait()
                with suppress(asyncio.QueueFull):
                    sub.queue.put_nowait(vessel)


class _Subscriber:
    """A single WebSocket subscriber: queue + bbox filter."""

    __slots__ = ("bbox", "id", "queue")

    def __init__(
        self,
        *,
        id: int,
        queue: asyncio.Queue[Vessel],
        bbox: tuple[float, float, float, float] | None,
    ) -> None:
        self.id = id
        self.queue = queue
        self.bbox = bbox

    def set_bbox(self, bbox: tuple[float, float, float, float] | None) -> None:
        self.bbox = bbox

    def matches(self, vessel: Vessel) -> bool:
        if self.bbox is None:
            return True
        min_lon, min_lat, max_lon, max_lat = self.bbox
        return min_lat <= vessel.lat <= max_lat and min_lon <= vessel.lon <= max_lon


# Module-level singleton that ingest.py publishes to.
broadcaster = Broadcaster()


# --- App --------------------------------------------------------------------


def create_app() -> FastAPI:
    app = FastAPI(title="ship-tracker", version="0.1.0")

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/api/healthz")
    async def healthz() -> dict[str, Any]:
        return {"ok": True}

    @app.get("/api/regions")
    async def regions() -> dict[str, Any]:
        stats = await db.fetch_region_stats(BOXES)
        out = []
        for name, b in BOXES.items():
            st = stats.get(name, {})
            out.append(
                {
                    "id": name,
                    "name": _region_label(name),
                    "description": WATCHLIST.boxes[name].description,
                    "bbox": [b["min_lon"], b["min_lat"], b["max_lon"], b["max_lat"]],
                    "positions": st.get("positions", 0),
                    "vessels": st.get("vessels", 0),
                    "latest": _format_ts(st["latest"]) if st.get("latest") else None,
                }
            )
        default = max(out, key=lambda r: r["positions"])["id"] if out else None
        return {"regions": out, "default": default}

    @app.get("/api/vessels/live")
    async def vessels_live(bbox: str | None = None, max_age_hours: float = 6.0) -> dict[str, Any]:
        box = _parse_bbox(bbox) if bbox else HORMUZ_BBOX
        vessels = await db.fetch_live_vessels(box, max_age_hours=max_age_hours)
        as_of = await db.fetch_data_as_of(box)
        return {
            "vessels": [_vessel_to_wire(v) for v in vessels],
            "as_of": _format_ts(as_of) if as_of else None,
        }

    @app.get("/api/vessels/{mmsi}")
    async def vessel_detail(mmsi: int) -> dict[str, Any]:
        result = await db.fetch_vessel_detail(mmsi)
        if result is None:
            raise HTTPException(status_code=404, detail="vessel not found")
        vessel, trail = result
        detail = VesselDetail(vessel=vessel, trail=trail)
        return {
            "vessel": _vessel_to_wire(detail.vessel),
            "trail": [
                {
                    "ts": _format_ts(p.ts),
                    "lat": p.lat,
                    "lon": p.lon,
                }
                for p in detail.trail
            ],
        }

    @app.get("/api/replay")
    async def replay(
        start: str,
        end: str,
        bbox: str = f"{HORMUZ_BBOX['min_lon']},{HORMUZ_BBOX['min_lat']},{HORMUZ_BBOX['max_lon']},{HORMUZ_BBOX['max_lat']}",
        step: int = 60,
    ) -> dict[str, Any]:
        # Parse datetimes
        try:
            start_dt = datetime.fromisoformat(start.replace("Z", "+00:00"))
            end_dt = datetime.fromisoformat(end.replace("Z", "+00:00"))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"invalid datetime: {exc}") from exc

        if start_dt.tzinfo is None:
            start_dt = start_dt.replace(tzinfo=UTC)
        if end_dt.tzinfo is None:
            end_dt = end_dt.replace(tzinfo=UTC)

        if start_dt >= end_dt:
            raise HTTPException(status_code=400, detail="start must be before end")

        window_secs = (end_dt - start_dt).total_seconds()
        if window_secs > 86400:
            raise HTTPException(status_code=400, detail="replay window exceeds 24 hours")

        # Parse bbox: "min_lon,min_lat,max_lon,max_lat"
        try:
            parts = [float(x) for x in bbox.split(",")]
            if len(parts) != 4:
                raise ValueError("expected 4 values")
            bbox_dict = {
                "min_lon": parts[0],
                "min_lat": parts[1],
                "max_lon": parts[2],
                "max_lat": parts[3],
            }
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"invalid bbox: {exc}") from exc

        # Clamp step
        step = max(30, min(3600, step))

        raw = await db.fetch_replay_frames(start_dt, end_dt, bbox_dict, step)

        frames = [
            {
                "ts": _format_ts(bin_ts),
                "vessels": {
                    r["mmsi"]: {
                        "mmsi": r["mmsi"],
                        "name": r["name"],
                        "ship_type": r["ship_type"],
                        "flag": r["flag"],
                        "lat": r["lat"],
                        "lon": r["lon"],
                        "course": r["course"],
                        "speed": r["speed"],
                        "heading": r["heading"],
                        "ts": _format_ts(bin_ts),
                        "fix_ts": _format_ts(r["fix_ts"]),
                        "watchlisted": r["watchlisted"],
                    }
                    for r in rows
                },
            }
            for bin_ts, rows in raw
        ]
        return {"frames": frames, "step": step}

    @app.get("/api/anomalies")
    async def anomalies_list(
        bbox: str | None = None, hours: int = 24, limit: int = 100
    ) -> dict[str, Any]:
        pool = db.get_pool()
        rows = await db.fetch_recent_anomalies(
            pool,
            hours=max(1, min(hours, 24 * 90)),
            limit=max(1, min(limit, 500)),
            bbox=_parse_bbox(bbox) if bbox else None,
        )
        return {"anomalies": [_row_to_anomaly(r) for r in rows]}

    @app.get("/api/anomalies/vessel/{mmsi}")
    async def anomalies_for_vessel(mmsi: int) -> dict[str, Any]:
        pool = db.get_pool()
        rows = await db.fetch_vessel_anomalies(pool, mmsi)
        return {"anomalies": [_row_to_anomaly(r) for r in rows]}

    @app.websocket("/api/vessels/stream")
    async def vessels_stream(websocket: WebSocket) -> None:
        await websocket.accept()
        default_bbox = (
            HORMUZ_BBOX["min_lon"],
            HORMUZ_BBOX["min_lat"],
            HORMUZ_BBOX["max_lon"],
            HORMUZ_BBOX["max_lat"],
        )
        sub = await broadcaster.subscribe(bbox=default_bbox)

        try:
            await websocket.send_text(
                WSMessage(type="ack", data={"bbox": list(default_bbox)}).model_dump_json()
            )

            async def pump_positions() -> None:
                while True:
                    vessel = await sub.queue.get()
                    payload = WSMessage(type="position", data=_vessel_to_wire(vessel))
                    await websocket.send_text(payload.model_dump_json())

            async def pump_client() -> None:
                while True:
                    raw = await websocket.receive_text()
                    try:
                        msg = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    if msg.get("type") == "subscribe":
                        bbox = msg.get("bbox")
                        if (
                            isinstance(bbox, list)
                            and len(bbox) == 4
                            and all(isinstance(x, (int, float)) for x in bbox)
                        ):
                            sub.set_bbox(tuple(float(x) for x in bbox))  # type: ignore[arg-type]
                            await websocket.send_text(
                                WSMessage(type="ack", data={"bbox": bbox}).model_dump_json()
                            )

            pump_task = asyncio.create_task(pump_positions())
            client_task = asyncio.create_task(pump_client())
            done, pending = await asyncio.wait(
                {pump_task, client_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()
                with suppress(asyncio.CancelledError, Exception):
                    await task
            for task in done:
                exc = task.exception()
                if exc and not isinstance(exc, WebSocketDisconnect):
                    raise exc
        except WebSocketDisconnect:
            pass
        finally:
            await broadcaster.unsubscribe(sub)

    return app


# --- Wire helpers -----------------------------------------------------------


def _format_ts(dt: Any) -> str:
    """Format a ``datetime`` (aware or naive) as ISO 8601 UTC with ``Z``."""
    from datetime import datetime

    if not isinstance(dt, datetime):
        return str(dt)
    dt = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


_REGION_LABELS = {
    "hormuz": "Strait of Hormuz",
    "fujairah_opl": "Fujairah OPL",
    "kerch_approaches": "Kerch approaches",
    "laconian_gulf": "Laconian Gulf",
    "malaysia_eopl": "Singapore Strait / Malaysia EOPL",
}


def _region_label(name: str) -> str:
    return _REGION_LABELS.get(name, name.replace("_", " ").title())


def _parse_bbox(bbox: str) -> dict[str, float]:
    """Parse ``min_lon,min_lat,max_lon,max_lat`` into the db helpers' dict form."""
    try:
        parts = [float(x) for x in bbox.split(",")]
        if len(parts) != 4:
            raise ValueError("expected 4 values")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"invalid bbox: {exc}") from exc
    return {"min_lon": parts[0], "min_lat": parts[1], "max_lon": parts[2], "max_lat": parts[3]}


def _row_to_anomaly(row: Any) -> dict[str, Any]:
    """Serialise an anomaly DB row to the wire format."""
    import json as _json

    details = row["details"]
    if isinstance(details, str):
        try:
            details = _json.loads(details)
        except Exception:
            details = {}
    return {
        "id": row["id"],
        "mmsi": row["mmsi"],
        "type": row["type"],
        "severity": row["severity"],
        "detected_at": _format_ts(row["detected_at"]),
        "start_ts": _format_ts(row["start_ts"]) if row["start_ts"] else None,
        "end_ts": _format_ts(row["end_ts"]) if row["end_ts"] else None,
        "lat": row["lat"],
        "lon": row["lon"],
        "details": details or {},
        "vessel_name": row["name"],
    }


def _vessel_to_wire(vessel: Vessel) -> dict[str, Any]:
    """Serialise a ``Vessel`` to the exact contract-described JSON shape."""
    return {
        "mmsi": vessel.mmsi,
        "imo": vessel.imo,
        "name": vessel.name,
        "ship_type": vessel.ship_type,
        "flag": vessel.flag,
        "lat": vessel.lat,
        "lon": vessel.lon,
        "course": vessel.course,
        "speed": vessel.speed,
        "heading": vessel.heading,
        "destination": vessel.destination,
        "ts": _format_ts(vessel.ts),
        "watchlisted": vessel.watchlisted,
    }
