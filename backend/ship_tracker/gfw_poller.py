"""Persistent six-hour GFW events and daily SAR grid reports, one process.

Each scope has its own checkpoint. A 14-day replay window accommodates delayed
publication; initial history is 30 days. Failed scopes retry after ten minutes.
SAR report cells remain explicitly aggregated and cannot establish dark hulls.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
from datetime import UTC, datetime, timedelta

from . import health
from .config import BOXES, WATCHLIST, settings
from .gfw import GFWClient, GFWError

logger = logging.getLogger(__name__)
SCHEMA = """
CREATE TABLE IF NOT EXISTS gfw_responses (
    id bigserial PRIMARY KEY, scope text NOT NULL, fetched_at timestamptz NOT NULL DEFAULT NOW(),
    raw jsonb NOT NULL
);
CREATE TABLE IF NOT EXISTS gfw_events (
    event_id text PRIMARY KEY, raw jsonb NOT NULL, scopes text[] NOT NULL,
    fetched_at timestamptz NOT NULL DEFAULT NOW(), validation_error text
);
CREATE TABLE IF NOT EXISTS gfw_identities (
    imo bigint PRIMARY KEY, raw jsonb NOT NULL, fetched_at timestamptz NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS sar_detections (
    record_key text PRIMARY KEY, raw jsonb NOT NULL, scopes text[] NOT NULL,
    lat double precision NOT NULL, lon double precision NOT NULL,
    time_bucket text NOT NULL, detections integer NOT NULL, matched boolean NOT NULL,
    precision text NOT NULL DEFAULT 'grid_cell_summary',
    spatial_resolution_degrees double precision NOT NULL DEFAULT 0.01,
    temporal_resolution text NOT NULL DEFAULT 'HOURLY', fetched_at timestamptz NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS poll_state (
    scope text PRIMARY KEY, last_success timestamptz, covered_until timestamptz,
    next_attempt timestamptz NOT NULL DEFAULT NOW(), last_error text,
    record_count integer, validation_errors integer NOT NULL DEFAULT 0
);
ALTER TABLE anomalies ALTER COLUMN mmsi DROP NOT NULL;
"""


def parse_time(value):
    if value is None:
        return None
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("event timestamp lacks timezone")
    return parsed.astimezone(UTC)


def event_anomaly(raw, scope, matches=()):
    event_id = raw.get("id")
    if not isinstance(event_id, str) or not event_id:
        raise ValueError("event missing id")
    kind = {
        "encounter": "sts_proximity",
        "loitering": "loitering",
        "gap": "ais_gap",
        "gap_start": "ais_gap",
        "port_visit": "port_visit",
    }.get(raw.get("type"))
    if kind is None:
        raise ValueError("unsupported event type")
    start, end = parse_time(raw.get("start")), parse_time(raw.get("end"))
    if start is None or (end is not None and end < start):
        raise ValueError("invalid event interval")
    position = raw.get("position") or {}
    lat, lon = position.get("lat"), position.get("lon")
    if lat is not None and lon is not None:
        lat, lon = float(lat), float(lon)
        if (
            not math.isfinite(lat)
            or not math.isfinite(lon)
            or not -90 <= lat <= 90
            or not -180 <= lon <= 180
        ):
            raise ValueError("invalid event coordinates")
    else:
        lat = lon = None
    vessel = raw.get("vessel") or {}
    ssvid = str(vessel.get("ssvid") or "")
    mmsi = int(ssvid) if len(ssvid) == 9 and ssvid.isdigit() else None
    details = {
        "gfw_event_id": event_id,
        "gfw_vessel": vessel,
        "gfw_event_type": raw["type"],
        "scopes": [scope],
        "attribution": "Powered by Global Fishing Watch",
        "interpretation": "Provider-derived activity; not independent proof of transfer or intentional AIS shutdown",
        "watchlist_matches": list(matches),
    }
    if scope.startswith("box:"):
        details["boxes"] = [scope[4:]]
    return (event_id, mmsi, kind, "high" if matches else "medium", start, end, lat, lon, details)


async def suppression_reason(conn, raw, matches):
    kind = raw.get("type")
    position = raw.get("position") or {}
    lat, lon = position.get("lat"), position.get("lon")
    if (
        kind in ("loitering", "encounter")
        and lat is not None
        and lon is not None
        and await conn.fetchval(
            """SELECT EXISTS(SELECT 1 FROM exclusion_zones
            WHERE active AND ST_Covers(geom::geometry,ST_SetSRID(ST_MakePoint($1,$2),4326)))""",
            float(lon),
            float(lat),
        )
    ):
        return "anchorage_exclusion"
    vessel_type = str((raw.get("vessel") or {}).get("type") or "").lower()
    if kind == "loitering" and not matches and vessel_type not in ("tanker", "cargo"):
        return "non_tanker_cargo_loitering"
    return None


async def store_events(conn, rows, scope, identity_matches, *, backfill=False):
    errors = 0
    for raw in rows:
        event_id = raw.get("id")
        if not isinstance(event_id, str) or not event_id:
            # Preserve malformed records for review without inventing a provider id.
            event_id = (
                "invalid:" + hashlib.sha256(json.dumps(raw, sort_keys=True).encode()).hexdigest()
            )
        error = None
        try:
            participant_ids = {(raw.get("vessel") or {}).get("id")}
            encounter = raw.get("encounter") or {}
            participant_ids.add((encounter.get("vessel") or {}).get("id"))
            matches = [m for key in participant_ids for m in identity_matches.get(key, [])]
            anomaly = event_anomaly(raw, scope, matches)
        except (ValueError, TypeError, AttributeError) as exc:
            error = str(exc)
            errors += 1
        await conn.execute(
            """
            INSERT INTO gfw_events(event_id,raw,scopes,validation_error) VALUES($1,$2::jsonb,ARRAY[$3::text],$4)
            ON CONFLICT(event_id) DO UPDATE SET raw=EXCLUDED.raw,fetched_at=NOW(),
              validation_error=EXCLUDED.validation_error,
              scopes=ARRAY(SELECT DISTINCT unnest(gfw_events.scopes || EXCLUDED.scopes))
        """,
            event_id,
            json.dumps(raw),
            scope,
            error,
        )
        if error is not None:
            continue
        eid, mmsi, kind, severity, start, end, lat, lon, details = anomaly
        # Provider records may be corrected, including coordinates and intervals.
        # Source plus event id is the stable identity, independent of MMSI.
        old = await conn.fetchval(
            "SELECT details FROM anomalies WHERE source='gfw' AND external_id=$1", eid
        )
        if old:
            old = json.loads(old) if isinstance(old, str) else old
            for key in ("scopes", "boxes"):
                details[key] = sorted(set(old.get(key, [])) | set(details.get(key, [])))
            if not details["watchlist_matches"]:
                details["watchlist_matches"] = old.get("watchlist_matches", [])
        if backfill or (old and old.get("historical_backfill")):
            details["historical_backfill"] = True
        reason = await suppression_reason(conn, raw, details["watchlist_matches"])
        if reason and backfill:
            details["suppression_reason"] = reason
        if reason and not backfill:
            # Preserve existing records and exports, but remove them from the active queue.
            await conn.execute(
                """UPDATE anomalies SET details=details || jsonb_build_object('suppression_reason',$2::text),
                updated_at=NOW() WHERE source='gfw' AND external_id=$1""",
                eid,
                reason,
            )
            continue
        await conn.execute(
            """
            INSERT INTO anomalies(mmsi,type,severity,start_ts,end_ts,lat,lon,details,source,external_id)
            VALUES($1,$2,$3,$4,$5,$6,$7,$8::jsonb,'gfw',$9)
            ON CONFLICT(source,external_id) WHERE external_id IS NOT NULL DO UPDATE SET
              mmsi=EXCLUDED.mmsi,type=EXCLUDED.type,
              severity=CASE WHEN anomalies.severity='high' THEN 'high' ELSE EXCLUDED.severity END,
              start_ts=EXCLUDED.start_ts,end_ts=EXCLUDED.end_ts,lat=EXCLUDED.lat,lon=EXCLUDED.lon,
              details=EXCLUDED.details,updated_at=NOW()
        """,
            mmsi,
            kind,
            severity,
            start,
            end,
            lat,
            lon,
            json.dumps(details),
            eid,
        )
    return errors


async def store_sar(conn, cells, scope):
    for cell in cells:
        if (
            not math.isfinite(cell.lat)
            or not math.isfinite(cell.lon)
            or not -90 <= cell.lat <= 90
            or not -180 <= cell.lon <= 180
        ):
            raise ValueError("invalid SAR cell coordinates")
        if cell.date in ("None", "") or cell.detections < 0:
            raise ValueError("invalid SAR cell date/count")
        key = hashlib.sha256(
            json.dumps(
                [
                    cell.raw.get("dataset"),
                    cell.lat,
                    cell.lon,
                    cell.date,
                    cell.matched,
                    cell.spatial_resolution_degrees,
                    cell.temporal_resolution,
                ]
            ).encode()
        ).hexdigest()
        await conn.execute(
            """
            INSERT INTO sar_detections(record_key,raw,scopes,lat,lon,time_bucket,detections,matched)
            VALUES($1,$2::jsonb,ARRAY[$3::text],$4,$5,$6,$7,$8)
            ON CONFLICT(record_key) DO UPDATE SET raw=EXCLUDED.raw,detections=EXCLUDED.detections,
              fetched_at=NOW(),scopes=ARRAY(SELECT DISTINCT unnest(sar_detections.scopes || EXCLUDED.scopes))
        """,
            key,
            json.dumps(cell.raw),
            scope,
            cell.lat,
            cell.lon,
            cell.date,
            cell.detections,
            cell.matched,
        )


def scopes():
    # Kerch deliberately remains inactive pending reporting research.
    for name, bbox in BOXES.items():
        if name != "kerch_approaches":
            yield "events:box:" + name, "box:" + name, bbox, None
            yield "sar:box:" + name, "box:" + name, bbox, None
    for vessel in WATCHLIST.vessels:
        yield f"events:imo:{vessel.imo}", f"imo:{vessel.imo}", None, vessel.imo


async def poll_scope(pool, client, key, scope, bbox, imo, *, now=None):
    now = now or datetime.now(UTC)
    state = await pool.fetchrow("SELECT * FROM poll_state WHERE scope=$1", key)
    if state and state["next_attempt"] > now:
        return
    end = now.replace(hour=0, minute=0, second=0, microsecond=0)
    start = (
        (state["covered_until"] - timedelta(days=14))
        if state and state["covered_until"]
        else end - timedelta(days=30)
    )
    start = start.replace(hour=0, minute=0, second=0, microsecond=0)
    errors = 0
    try:
        client.responses.clear()
        matches = {}
        identities = await pool.fetch("SELECT imo,raw FROM gfw_identities")
        by_imo = {v.imo: v for v in WATCHLIST.vessels}
        for record in identities:
            if record["imo"] not in by_imo:
                continue
            hits = json.loads(record["raw"]) if isinstance(record["raw"], str) else record["raw"]
            for hit in hits:
                if hit.get("imo") == record["imo"] and hit.get("id"):
                    matches.setdefault(hit["id"], []).append(
                        by_imo[record["imo"]].model_dump(mode="json")
                    )
        vessel_ids = None
        if imo is not None:
            hits = await client.search_vessels(str(imo), limit=50)
            await pool.execute(
                """INSERT INTO gfw_identities(imo,raw) VALUES($1,$2::jsonb)
                ON CONFLICT(imo) DO UPDATE SET raw=EXCLUDED.raw,fetched_at=NOW()""",
                imo,
                json.dumps(hits),
            )
            vessel_ids = sorted({h["id"] for h in hits if h.get("imo") == imo and h.get("id")})
            if not vessel_ids:
                raise GFWError(
                    f"No exact IMO identity resolved for {imo}; no global fallback query"
                )
            for vid in vessel_ids:
                matches[vid] = [by_imo[imo].model_dump(mode="json")]
        sar = key.startswith("sar:")
        rows = (
            await client.sar_detections(bbox, start, end)
            if sar
            else await client.events(
                ["ENCOUNTER", "LOITERING", "GAP"], start, end, bbox=bbox, vessel_ids=vessel_ids
            )
        )
        async with pool.acquire() as conn, conn.transaction():
            for response in client.responses:
                await conn.execute(
                    "INSERT INTO gfw_responses(scope,raw) VALUES($1,$2::jsonb)",
                    key,
                    json.dumps(response),
                )
            errors = 0
            if sar:
                await store_sar(conn, rows, scope)
            else:
                errors = await store_events(conn, rows, scope, matches)
            if not errors:
                await conn.execute(
                    """
                    INSERT INTO poll_state(scope,last_success,covered_until,next_attempt,record_count)
                    VALUES($1,$2,$3,$4,$5) ON CONFLICT(scope) DO UPDATE SET last_success=$2,
                    covered_until=$3,next_attempt=$4,last_error=NULL,record_count=$5,validation_errors=0
                """,
                    key,
                    now,
                    end,
                    now + timedelta(hours=24 if sar else 6),
                    len(rows),
                )
        if errors:
            raise ValueError(
                f"{errors} invalid GFW event records retained for review; checkpoint not advanced"
            )
        logger.info("GFW %s: %d records saved", key, len(rows))
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        # Store bounded error text, never request headers or token values.
        message = str(exc).replace(settings.gfw_api_token or "\0", "[REDACTED]")[:1000]
        await pool.execute(
            """INSERT INTO poll_state(scope,next_attempt,last_error,validation_errors) VALUES($1,$2,$3,$4)
            ON CONFLICT(scope) DO UPDATE SET next_attempt=$2,last_error=$3,validation_errors=$4""",
            key,
            now + timedelta(minutes=10),
            message,
            errors,
        )
        logger.warning("GFW %s failed: %s", key, message)


def _is_db_error(exc: BaseException) -> bool:
    """True for Postgres-side failures; GFW HTTP errors stay ordinary errors."""
    import asyncpg

    cur: BaseException | None = exc
    while cur is not None:
        if isinstance(cur, (asyncpg.PostgresConnectionError, asyncpg.InterfaceError, ConnectionRefusedError)):
            return True
        cur = cur.__cause__ or cur.__context__
    return False


async def run_gfw_poller(pool):
    if not settings.gfw_api_token or settings.mock_ais:
        logger.info("GFW polling disabled (token missing or synthetic mode)")
        return
    async with GFWClient() as client:
        while True:
            await health.wait_until_up()
            try:
                from .fleet_backfill import run_backfill

                if not await run_backfill(pool):
                    await asyncio.sleep(60)
                    continue
                # Event scopes first, SAR reports strictly sequential (provider limit).
                jobs = sorted(scopes(), key=lambda s: (s[0].startswith("sar:"), s[3] is None, s[0]))
                for job in jobs:
                    await poll_scope(pool, client, *job)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if health.is_connection_error(exc) and health.is_down():
                    continue
                if health.is_connection_error(exc) and _is_db_error(exc):
                    health.mark_down(exc)
                    continue
                logger.exception("GFW poll cycle failed")
            await asyncio.sleep(60)
