"""AIS ingestion: AISStream.io WebSocket client + a synthetic mock feeder.

Two modes, selected by ``settings.mock_ais``:

1. **Live mode** — opens a WebSocket to ``wss://stream.aisstream.io/v0/stream``,
   subscribes to the Hormuz bbox, decodes incoming messages, and upserts rows.
2. **Mock mode** — spawns ~15 synthetic vessels inside the Hormuz bbox and
   advances each by a small delta every 2s. Lets us verify the full stack
   (DB writes, REST, WebSocket fanout) without an API key.

Both modes publish each new position to the in-memory broadcaster in
``api.broadcaster`` so WebSocket clients see positions as they arrive.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import random
from datetime import UTC, datetime
from typing import Any

import httpx
import websockets

from . import db, health, raw_archive
from .config import HORMUZ_BBOX, aisstream_boxes, settings
from .models import Vessel

logger = logging.getLogger(__name__)


AISSTREAM_URL = "wss://stream.aisstream.io/v0/stream"


# --- Ship type normalisation ------------------------------------------------


def normalise_ship_type(code: int | None) -> str:
    """Map the AIS integer ship-type code to a normalised string.

    See ITU-R M.1371 §3.3.8.2.3.2. We collapse the cargo/tanker/fishing/etc.
    ranges to single strings that the frontend can key styling on.
    """
    if code is None:
        return "other"
    if 70 <= code <= 79:
        return "cargo"
    if 80 <= code <= 89:
        return "tanker"
    if code == 30:
        return "fishing"
    if 60 <= code <= 69:
        return "passenger"
    if code in (31, 32, 52):
        return "tug"
    return "other"


# --- Live AISStream client --------------------------------------------------


async def run_aisstream_client(broadcaster: Any) -> None:
    """Connect to AISStream and feed the DB + broadcaster forever.

    ``broadcaster`` is the ``api.Broadcaster`` instance (typed loosely to avoid
    a circular import). On transport errors we back off and reconnect.
    """
    if not settings.aisstream_api_key:
        raise RuntimeError(
            "AISSTREAM_API_KEY is not set but MOCK_AIS=0. Set MOCK_AIS=1 for"
            " local dev or provide a key. Refusing to start a backend that"
            " would silently ingest nothing."
        )

    subscribe_msg = {
        "APIKey": settings.aisstream_api_key,
        "BoundingBoxes": aisstream_boxes(),
        "FilterMessageTypes": ["PositionReport", "ShipStaticData"],
    }

    backoff = 1.0
    _frame_error = health.RateLimitedTraceback(logger, "Failed to handle AISStream frame")
    while True:
        await health.wait_until_up()
        try:
            logger.info("Connecting to AISStream at %s", AISSTREAM_URL)
            async with websockets.connect(AISSTREAM_URL, ping_interval=20) as ws:
                await ws.send(json.dumps(subscribe_msg))
                got_data = False
                async for raw in ws:
                    raw_archive.save(raw, "regional")
                    try:
                        msg = json.loads(raw)
                    except json.JSONDecodeError:
                        logger.warning("Dropping non-JSON AISStream frame")
                        continue
                    if "error" in msg and "MessageType" not in msg:
                        # AISStream reports bad keys / bad boxes as an error
                        # frame and then closes. Surface it loudly.
                        logger.error("AISStream error frame: %s", msg.get("error"))
                        continue
                    if not got_data:
                        got_data = True
                        backoff = 1.0
                    try:
                        await _handle_aisstream_message(msg, broadcaster)
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        if health.is_connection_error(exc):
                            # Database gone: close the socket rather than log a
                            # traceback for every frame, and wait for it below.
                            health.mark_down(exc)
                            health.note_dropped()
                            raise health.DatabaseDown from exc
                        # One bad frame must not drop the socket.
                        _frame_error()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if health.is_connection_error(exc) and (health.is_down() or isinstance(exc, health.DatabaseDown)):
                await health.wait_until_up()
                backoff = 1.0
                continue
            logger.warning("AISStream connection error: %s (reconnecting)", exc)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30.0)


async def _handle_aisstream_message(msg: dict[str, Any], broadcaster: Any) -> None:
    """Handle a single decoded AISStream frame."""
    msg_type = msg.get("MessageType")
    meta = msg.get("MetaData") or {}
    mmsi = meta.get("MMSI") or meta.get("MMSI_String")
    if mmsi is None:
        return
    try:
        mmsi = int(mmsi)
    except (TypeError, ValueError):
        return

    ts_raw = meta.get("time_utc") or meta.get("TimeReceived")
    ts = _parse_ts(ts_raw)
    if ts is None:
        # Never fabricate a timestamp on an evidence record.
        logger.warning("Dropping frame for MMSI %s with unparseable time %r", mmsi, ts_raw)
        return
    name = meta.get("ShipName") or None
    if isinstance(name, str):
        name = name.strip() or None

    body = msg.get("Message") or {}

    if msg_type == "PositionReport":
        pr = body.get("PositionReport") or {}
        lat = pr.get("Latitude")
        lon = pr.get("Longitude")
        if lat is None or lon is None:
            return
        # AIS "not available" sentinels: lat 91, lon 181, SOG 102.3, COG 360.
        if not (-90.0 <= float(lat) <= 90.0 and -180.0 <= float(lon) <= 180.0):
            return
        course = pr.get("Cog")
        if course is not None and not (0 <= float(course) < 360.0):
            course = None
        speed = pr.get("Sog")
        if speed is not None and not (0 <= float(speed) < 102.3):
            speed = None
        heading_raw = pr.get("TrueHeading")
        heading = (
            int(heading_raw) if heading_raw is not None and 0 <= float(heading_raw) < 360 else None
        )
        nav_raw = pr.get("NavigationalStatus")
        nav_status = int(nav_raw) if nav_raw is not None and 0 <= int(nav_raw) <= 15 else None

        await db.upsert_vessel(mmsi=mmsi, name=name, last_seen=ts)
        await db.insert_position(
            ts=ts,
            mmsi=mmsi,
            lat=float(lat),
            lon=float(lon),
            course=float(course) if course is not None else None,
            speed=float(speed) if speed is not None else None,
            heading=heading,
            nav_status=nav_status,
        )

        vessel = Vessel(
            mmsi=mmsi,
            name=name,
            lat=float(lat),
            lon=float(lon),
            course=float(course) if course is not None else None,
            speed=float(speed) if speed is not None else None,
            heading=heading,
            ts=ts,
        )
        await broadcaster.publish(vessel)

    elif msg_type == "ShipStaticData":
        static = body.get("ShipStaticData") or {}
        imo_val = static.get("ImoNumber")
        try:
            imo = int(imo_val) if imo_val not in (None, 0) else None
        except (TypeError, ValueError):
            imo = None
        destination = static.get("Destination")
        if isinstance(destination, str):
            destination = destination.strip() or None
        ship_type_code = static.get("Type")
        try:
            ship_type_code = int(ship_type_code) if ship_type_code is not None else None
        except (TypeError, ValueError):
            ship_type_code = None
        ship_type = normalise_ship_type(ship_type_code) if ship_type_code else None
        callsign = static.get("CallSign")
        if isinstance(callsign, str):
            callsign = callsign.strip() or None
        draught_raw = static.get("MaximumStaticDraught")
        try:
            draught = float(draught_raw) if draught_raw not in (None, 0) else None
        except (TypeError, ValueError):
            draught = None
        dims = _parse_dimension(static.get("Dimension"))

        await db.upsert_vessel(
            mmsi=mmsi,
            imo=imo,
            name=name,
            ship_type=ship_type,
            destination=destination,
            callsign=callsign,
            draught=draught,
            last_seen=ts,
        )
        if dims is not None:
            await db.update_dimensions(mmsi, *dims)


def _parse_dimension(dim: Any) -> tuple[int, int, int, int] | None:
    """AIS Dimension: A/B are metres from the antenna to bow/stern, C/D to port/starboard.

    Returns None when absent or all zero (zero means "not available" in AIS).
    """
    if not isinstance(dim, dict):
        return None
    try:
        a, b, c, d = (int(dim.get(k) or 0) for k in ("A", "B", "C", "D"))
    except (TypeError, ValueError):
        return None
    if a + b <= 0 or min(a, b, c, d) < 0:
        return None
    return a, b, c, d


def _parse_ts(value: Any) -> datetime | None:
    """Best-effort parse of an AISStream timestamp into an aware UTC datetime."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(value, tz=UTC)
        except (ValueError, OverflowError, OSError):
            return None
    if not isinstance(value, str):
        return None
    candidate = value.strip()
    if not candidate:
        return None
    # AISStream sometimes emits fractional seconds + " +0000 UTC"; strip it.
    candidate = candidate.replace(" +0000 UTC", "")
    candidate = candidate.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(candidate)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


# --- Mock feeder ------------------------------------------------------------

_MOCK_SEED = 42
_MOCK_TICK_SECONDS = 2.0


_MOCK_NAMES = [
    "GULF VOYAGER",
    "DESERT STAR",
    "HORMUZ PRIDE",
    "BANDAR HOPE",
    "FUJAIRAH DAWN",
    "ARABIAN MOON",
    "MUSANDAM",
    "STRAIT RUNNER",
    "PERSIAN ROSE",
    "SHARAF STAR",
    "QESHM EXPRESS",
    "BANDAR SEA",
    "EAST VENTURE",
    "BAYT AL MALEK",
    "BLUE DHOW",
]

_MOCK_FLAGS = ["PA", "LR", "MH", "IR", "AE", "CY", "MT", "SG", "TZ", "CM"]
_MOCK_DESTINATIONS = [
    "FUJAIRAH",
    "JEBEL ALI",
    "BANDAR ABBAS",
    "KHOR FAKKAN",
    "DUBAI",
    "BANDAR IMAM",
    "SOHAR",
    "KHARG",
]
_MOCK_TYPES = ["tanker", "tanker", "tanker", "cargo", "cargo", "fishing", "passenger", "tug"]


class _MockVessel:
    """One synthetic vessel, carried forward in memory between ticks."""

    __slots__ = (
        "course",
        "destination",
        "flag",
        "heading",
        "imo",
        "lat",
        "lon",
        "mmsi",
        "name",
        "ship_type",
        "speed",
    )

    def __init__(self, rng: random.Random) -> None:
        self.mmsi = rng.randint(200_000_000, 799_999_999)
        self.imo = rng.randint(9_000_000, 9_999_999)
        self.name = rng.choice(_MOCK_NAMES)
        self.ship_type = rng.choice(_MOCK_TYPES)
        self.flag = rng.choice(_MOCK_FLAGS)
        self.destination = rng.choice(_MOCK_DESTINATIONS)
        self.lat = rng.uniform(HORMUZ_BBOX["min_lat"] + 0.1, HORMUZ_BBOX["max_lat"] - 0.1)
        self.lon = rng.uniform(HORMUZ_BBOX["min_lon"] + 0.1, HORMUZ_BBOX["max_lon"] - 0.1)
        self.course = rng.uniform(0.0, 360.0)
        self.speed = rng.uniform(4.0, 15.0)
        self.heading = int(self.course) % 360

    def step(self, rng: random.Random, dt_seconds: float) -> None:
        """Advance this vessel by ``dt_seconds`` along its current course.

        Flat-earth approximation: 1 degree of latitude is ~60 nautical miles,
        and 1 degree of longitude is ``60 * cos(lat)`` nautical miles. Speed
        is in knots (nm/h).
        """
        # Occasional small course jitter so trails look alive.
        self.course = (self.course + rng.uniform(-3.0, 3.0)) % 360.0
        self.heading = int(self.course)

        distance_nm = self.speed * (dt_seconds / 3600.0)
        bearing_rad = math.radians(self.course)
        dlat = distance_nm * math.cos(bearing_rad) / 60.0
        cos_lat = math.cos(math.radians(self.lat)) or 1e-6
        dlon = distance_nm * math.sin(bearing_rad) / (60.0 * cos_lat)

        new_lat = self.lat + dlat
        new_lon = self.lon + dlon

        # Bounce off bbox edges by flipping the relevant heading component.
        if new_lat < HORMUZ_BBOX["min_lat"] + 0.05 or new_lat > HORMUZ_BBOX["max_lat"] - 0.05:
            self.course = (180.0 - self.course) % 360.0
            new_lat = self.lat
        if new_lon < HORMUZ_BBOX["min_lon"] + 0.05 or new_lon > HORMUZ_BBOX["max_lon"] - 0.05:
            self.course = (360.0 - self.course) % 360.0
            new_lon = self.lon

        self.lat = new_lat
        self.lon = new_lon
        self.heading = int(self.course) % 360


async def run_mock_feed(broadcaster: Any, *, count: int = 15) -> None:
    """Emit synthetic vessels forever, writing them to the DB and broadcaster."""
    from .mock_scenarios import seed_scenarios, tick_scenarios

    await seed_scenarios(datetime.now(tz=UTC))
    logger.warning("SYNTHETIC scenario histories seeded; this database is NOT reporting evidence")
    rng = random.Random(_MOCK_SEED)
    fleet = [_MockVessel(rng) for _ in range(count)]
    logger.info("Mock AIS feed running with %d synthetic vessels", count)

    # Seed the vessels identity rows once so REST reads have static data.
    now = datetime.now(tz=UTC)
    for v in fleet:
        await db.upsert_vessel(
            mmsi=v.mmsi,
            imo=v.imo,
            name=v.name,
            ship_type=v.ship_type,
            flag=v.flag,
            destination=v.destination,
            last_seen=now,
        )

    while True:
        try:
            now = datetime.now(tz=UTC)
            await tick_scenarios(now)
            for v in fleet:
                v.step(rng, _MOCK_TICK_SECONDS)
                await db.insert_position(
                    ts=now,
                    mmsi=v.mmsi,
                    lat=v.lat,
                    lon=v.lon,
                    course=v.course,
                    speed=v.speed,
                    heading=v.heading,
                )
                await db.upsert_vessel(mmsi=v.mmsi, last_seen=now)
                vessel = Vessel(
                    mmsi=v.mmsi,
                    imo=v.imo,
                    name=v.name,
                    ship_type=v.ship_type,
                    flag=v.flag,
                    destination=v.destination,
                    lat=v.lat,
                    lon=v.lon,
                    course=v.course,
                    speed=v.speed,
                    heading=v.heading,
                    ts=now,
                )
                await broadcaster.publish(vessel)
            await asyncio.sleep(_MOCK_TICK_SECONDS)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("Mock feeder tick failed: %s", exc)
            await asyncio.sleep(1.0)


# --- Entry point ------------------------------------------------------------


async def run_ingest(broadcaster: Any) -> None:
    """Dispatch to the correct ingest mode based on settings."""
    if settings.mock_ais:
        await run_mock_feed(broadcaster)
    else:
        from .watchlist_streams import run_watchlist_streams

        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(run_aisstream_client(broadcaster))
            tasks.create_task(run_watchlist_streams(broadcaster))


# We pull httpx in at import time so the dependency is pinned by pyproject.toml
# even though the initial ingest paths don't use it yet (shadow-fleet enrichment
# will hit external REST APIs from a future worker).
_ = httpx
