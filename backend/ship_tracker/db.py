"""Async Postgres / TimescaleDB access.

This module owns the asyncpg connection pool, the schema bootstrap, and the
small number of helper functions that the ingest loop + API routes need.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import Any

import asyncpg

from . import identity
from .config import EXCLUSION_ZONES, HORMUZ_BBOX, WATCHLIST, settings
from .models import TrailPoint, Vessel

logger = logging.getLogger(__name__)


# --- Schema -----------------------------------------------------------------

SCHEMA_SQL = """
CREATE EXTENSION IF NOT EXISTS postgis;
CREATE EXTENSION IF NOT EXISTS timescaledb;

CREATE TABLE IF NOT EXISTS vessels (
    mmsi BIGINT PRIMARY KEY,
    imo BIGINT,
    name TEXT,
    ship_type TEXT,
    flag TEXT,
    destination TEXT,
    last_seen TIMESTAMPTZ
);
ALTER TABLE vessels ADD COLUMN IF NOT EXISTS callsign TEXT;
ALTER TABLE vessels ADD COLUMN IF NOT EXISTS draught REAL;
ALTER TABLE vessels ADD COLUMN IF NOT EXISTS watchlisted BOOLEAN NOT NULL DEFAULT FALSE;
-- AIS antenna offsets (metres to bow, stern, port, starboard); length = A + B.
ALTER TABLE vessels ADD COLUMN IF NOT EXISTS dim_a SMALLINT;
ALTER TABLE vessels ADD COLUMN IF NOT EXISTS dim_b SMALLINT;
ALTER TABLE vessels ADD COLUMN IF NOT EXISTS dim_c SMALLINT;
ALTER TABLE vessels ADD COLUMN IF NOT EXISTS dim_d SMALLINT;
ALTER TABLE vessels ADD COLUMN IF NOT EXISTS length_m SMALLINT;
ALTER TABLE vessels ADD COLUMN IF NOT EXISTS beam_m SMALLINT;

-- Append-only log of identity changes (name, IMO, destination, draught...).
-- Renames and draught changes are evidence; the vessels row only keeps the
-- latest value.
CREATE TABLE IF NOT EXISTS vessel_static_history (
    id BIGSERIAL PRIMARY KEY,
    mmsi BIGINT NOT NULL,
    ts TIMESTAMPTZ NOT NULL,
    field TEXT NOT NULL,
    old_value TEXT,
    new_value TEXT
);
CREATE INDEX IF NOT EXISTS idx_static_history_mmsi ON vessel_static_history (mmsi, ts DESC);

CREATE TABLE IF NOT EXISTS ais_positions (
    ts TIMESTAMPTZ NOT NULL,
    mmsi BIGINT NOT NULL,
    lat DOUBLE PRECISION NOT NULL,
    lon DOUBLE PRECISION NOT NULL,
    course REAL,
    speed REAL,
    heading SMALLINT,
    geom GEOGRAPHY(POINT, 4326)
);
ALTER TABLE ais_positions ADD COLUMN IF NOT EXISTS nav_status SMALLINT;
ALTER TABLE ais_positions ADD COLUMN IF NOT EXISTS imo BIGINT;
CREATE INDEX IF NOT EXISTS idx_positions_imo_ts ON ais_positions (imo, ts DESC);

SELECT create_hypertable('ais_positions', 'ts', if_not_exists => TRUE, migrate_data => TRUE);
SELECT add_retention_policy('ais_positions', INTERVAL '180 days', if_not_exists => TRUE);

CREATE INDEX IF NOT EXISTS idx_positions_mmsi_ts ON ais_positions (mmsi, ts DESC);
CREATE INDEX IF NOT EXISTS idx_positions_ts ON ais_positions (ts DESC);
CREATE INDEX IF NOT EXISTS idx_positions_geom ON ais_positions USING GIST (geom);

-- Anchorages and port approaches excluded from loitering / STS rules.
CREATE TABLE IF NOT EXISTS exclusion_zones (
    name TEXT PRIMARY KEY,
    geom GEOGRAPHY(POLYGON, 4326) NOT NULL
);
ALTER TABLE exclusion_zones ADD COLUMN IF NOT EXISTS active BOOLEAN NOT NULL DEFAULT TRUE;

CREATE TABLE IF NOT EXISTS anomalies (
    id BIGSERIAL PRIMARY KEY,
    mmsi BIGINT NOT NULL,
    type TEXT NOT NULL,
    severity TEXT NOT NULL,
    detected_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    start_ts TIMESTAMPTZ,
    end_ts TIMESTAMPTZ,
    lat DOUBLE PRECISION,
    lon DOUBLE PRECISION,
    details JSONB
);
-- 'rule' for our own detectors, 'gfw' for Global Fishing Watch events,
-- 'sar' for dark-vessel cross-matches. external_id dedups upstream ids.
ALTER TABLE anomalies ADD COLUMN IF NOT EXISTS source TEXT NOT NULL DEFAULT 'rule';
ALTER TABLE anomalies ADD COLUMN IF NOT EXISTS external_id TEXT;
ALTER TABLE anomalies ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW();

CREATE INDEX IF NOT EXISTS idx_anomalies_mmsi ON anomalies (mmsi, detected_at DESC);
CREATE INDEX IF NOT EXISTS idx_anomalies_type_ts ON anomalies (type, detected_at DESC);
CREATE UNIQUE INDEX IF NOT EXISTS idx_anomalies_external
    ON anomalies (source, external_id) WHERE external_id IS NOT NULL;
"""


# --- Pool management --------------------------------------------------------

_pool: asyncpg.Pool | None = None


async def init_pool() -> asyncpg.Pool:
    """Create the global asyncpg pool if not already created."""
    global _pool
    if _pool is None:
        logger.info("Connecting to Postgres at %s", _redact_dsn(settings.database_url))
        _pool = await asyncpg.create_pool(
            dsn=settings.database_url,
            min_size=1,
            max_size=10,
            command_timeout=30,
        )
    return _pool


async def close_pool() -> None:
    global _pool
    if _pool is not None:
        # A connection stuck on a dead server can block close() forever, which
        # left a zombie watcher in December 2026. Give it 10 s, then terminate.
        try:
            await asyncio.wait_for(_pool.close(), timeout=10)
        except (TimeoutError, Exception):
            _pool.terminate()
        _pool = None


def get_pool() -> asyncpg.Pool:
    if _pool is None:
        raise RuntimeError("DB pool not initialised. Call init_pool() first.")
    return _pool


def _redact_dsn(dsn: str) -> str:
    """Redact the password in a DSN for logging."""
    try:
        scheme, rest = dsn.split("://", 1)
        if "@" in rest:
            creds, host = rest.split("@", 1)
            if ":" in creds:
                user, _ = creds.split(":", 1)
                return f"{scheme}://{user}:***@{host}"
        return dsn
    except Exception:
        return "<redacted>"


async def init_schema() -> None:
    """Run the schema bootstrap. Idempotent."""
    pool = await init_pool()
    async with pool.acquire() as conn:
        await conn.execute(SCHEMA_SQL)
        await conn.execute(identity.SCHEMA)
        from .gfw_poller import SCHEMA as GFW_SCHEMA

        await conn.execute(GFW_SCHEMA)
        from .evidence import SCHEMA as EVIDENCE_SCHEMA

        await conn.execute(EVIDENCE_SCHEMA)
        # Configuration is authoritative; disable removed exclusions without deleting history.
        await conn.execute(
            "UPDATE exclusion_zones SET active = FALSE WHERE NOT (name = ANY($1::text[]));",
            list(EXCLUSION_ZONES),
        )
        for name, z in EXCLUSION_ZONES.items():
            await conn.execute(
                """
                INSERT INTO exclusion_zones (name, geom)
                VALUES ($1, ST_MakeEnvelope($2, $3, $4, $5, 4326)::geography)
                ON CONFLICT (name) DO UPDATE SET geom = EXCLUDED.geom, active = TRUE;
                """,
                name,
                z["min_lon"],
                z["min_lat"],
                z["max_lon"],
                z["max_lat"],
            )
        await refresh_watchlist_flags(conn)
    logger.info("Database schema ready (%d watchlist entries)", len(WATCHLIST.vessels))


_WATCHLIST_MATCH = "COALESCE(v.imo = ANY($1::bigint[]), FALSE)"


async def refresh_watchlist_flags(conn, mmsi: int | None = None) -> None:
    """Recompute from configured identifiers, including removals and late static data."""
    identifiers = [v.imo for v in WATCHLIST.vessels]
    query = "UPDATE vessels v SET watchlisted = " + _WATCHLIST_MATCH
    if mmsi is None:
        await conn.execute(query, identifiers)
    else:
        await conn.execute(query + " WHERE v.mmsi = $2", identifiers, mmsi)


# --- Write helpers ----------------------------------------------------------


_TRACKED_STATIC_FIELDS = ("imo", "name", "ship_type", "flag", "destination", "callsign", "draught")


async def upsert_vessel(
    *,
    mmsi: int,
    imo: int | None = None,
    name: str | None = None,
    ship_type: str | None = None,
    flag: str | None = None,
    destination: str | None = None,
    callsign: str | None = None,
    draught: float | None = None,
    last_seen: datetime | None = None,
) -> None:
    """Insert or update a vessel identity row, logging every static change.

    Fields that arrive as ``None`` are preserved from the previous row via
    ``COALESCE`` so that a position-only update does not clobber static data.
    Any field that arrives non-null and differs from the stored value is
    appended to ``vessel_static_history`` before the overwrite.
    """
    pool = await init_pool()
    if not identity.valid_imo(imo):
        imo = None
    incoming = {
        "imo": imo,
        "name": name,
        "ship_type": ship_type,
        "flag": flag,
        "destination": destination,
        "callsign": callsign,
        "draught": draught,
    }
    async with pool.acquire() as conn, conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock($1, 81429)", mmsi)
        await identity.record_identity(conn, mmsi=mmsi, imo=imo, name=name, ts=last_seen)
        await identity.observe_name(conn, mmsi=mmsi, name=name, ts=last_seen)
        prev = await conn.fetchrow(
            "SELECT imo, name, ship_type, flag, destination, callsign, draught, last_seen"
            " FROM vessels WHERE mmsi = $1 FOR UPDATE;",
            mmsi,
        )
        if prev is not None:
            if (
                last_seen is not None
                and prev["last_seen"] is not None
                and last_seen < prev["last_seen"]
            ):
                incoming = {
                    field: (prev[field] if prev[field] is not None else value)
                    for field, value in incoming.items()
                }
                imo, name, ship_type, flag, destination, callsign, draught = (
                    incoming[f] for f in _TRACKED_STATIC_FIELDS
                )
            changes = [
                (f, prev[f], v)
                for f, v in incoming.items()
                if v is not None and prev[f] is not None and _norm(prev[f]) != _norm(v)
            ]
            if changes:
                await conn.executemany(
                    "INSERT INTO vessel_static_history (mmsi, ts, field, old_value, new_value)"
                    " VALUES ($1, $2, $3, $4, $5);",
                    [
                        (mmsi, last_seen or datetime.now(tz=UTC), f, str(o), str(n))
                        for f, o, n in changes
                    ],
                )
        await conn.execute(
            """
            INSERT INTO vessels
                (mmsi, imo, name, ship_type, flag, destination, callsign, draught, last_seen)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
            ON CONFLICT (mmsi) DO UPDATE SET
                imo = COALESCE(EXCLUDED.imo, vessels.imo),
                name = COALESCE(EXCLUDED.name, vessels.name),
                ship_type = COALESCE(EXCLUDED.ship_type, vessels.ship_type),
                flag = COALESCE(EXCLUDED.flag, vessels.flag),
                destination = COALESCE(EXCLUDED.destination, vessels.destination),
                callsign = COALESCE(EXCLUDED.callsign, vessels.callsign),
                draught = COALESCE(EXCLUDED.draught, vessels.draught),
                last_seen = GREATEST(EXCLUDED.last_seen, vessels.last_seen);
            """,
            mmsi,
            imo,
            name,
            ship_type,
            flag,
            destination,
            callsign,
            draught,
            last_seen,
        )
        await conn.execute(
            """UPDATE vessels SET imo=(SELECT o.imo FROM ais_identity_observations o
            WHERE o.mmsi=$1 ORDER BY o.ts DESC LIMIT 1)
            WHERE mmsi=$1 AND EXISTS(SELECT 1 FROM ais_identity_observations WHERE mmsi=$1)""",
            mmsi,
        )
        await refresh_watchlist_flags(conn, mmsi)



async def update_dimensions(mmsi: int, a: int, b: int, c: int, d: int) -> None:
    """Store the latest broadcast hull dimensions and antenna offsets."""
    pool = await init_pool()
    await pool.execute(
        """UPDATE vessels SET dim_a=$2::int, dim_b=$3::int, dim_c=$4::int, dim_d=$5::int,
               length_m=$2::int + $3::int,
               beam_m=CASE WHEN $4::int + $5::int > 0 THEN $4::int + $5::int END
           WHERE mmsi=$1""",
        mmsi, a, b, c, d,
    )

def _norm(v: Any) -> Any:
    if isinstance(v, float):
        return round(v, 1)
    if isinstance(v, str):
        return v.strip().upper()
    return v


async def insert_position(
    *,
    ts: datetime,
    mmsi: int,
    lat: float,
    lon: float,
    course: float | None = None,
    speed: float | None = None,
    heading: int | None = None,
    nav_status: int | None = None,
) -> None:
    """Insert a single AIS position into the hypertable."""
    pool = await init_pool()
    await pool.execute(
        """
        INSERT INTO ais_positions (ts, mmsi, lat, lon, course, speed, heading, nav_status, geom, imo)
        VALUES (
            $1, $2, $3, $4, $5, $6, $7, $8,
            ST_SetSRID(ST_MakePoint($4, $3), 4326)::geography,
            (SELECT imo FROM ais_identity_observations WHERE mmsi=$2 AND ts<=$1 ORDER BY ts DESC LIMIT 1)
        );
        """,
        ts,
        mmsi,
        lat,
        lon,
        course,
        speed,
        heading,
        nav_status,
    )


# --- Read helpers -----------------------------------------------------------


async def fetch_live_vessels(
    bbox: dict[str, float] | None = None,
    max_age_hours: float = 6.0,
) -> list[Vessel]:
    """Return the latest position for every vessel currently inside ``bbox``.

    The bbox defaults to the Hormuz rectangle. Uses ``DISTINCT ON (mmsi)``
    against the hypertable and joins the identity table for static fields.
    """
    b = bbox or HORMUZ_BBOX
    pool = await init_pool()
    rows = await pool.fetch(
        """
        SELECT DISTINCT ON (p.mmsi)
            p.mmsi,
            p.ts,
            p.lat,
            p.lon,
            p.course,
            p.speed,
            p.heading,
            v.imo,
            v.name,
            v.ship_type,
            v.flag,
            v.destination,
            COALESCE(v.watchlisted, FALSE) AS watchlisted
        FROM ais_positions p
        LEFT JOIN vessels v ON v.mmsi = p.mmsi
        WHERE p.lat BETWEEN $1 AND $2
          AND p.lon BETWEEN $3 AND $4
          AND p.ts >= (
              SELECT max(ts) FROM ais_positions
              WHERE lat BETWEEN $1 AND $2 AND lon BETWEEN $3 AND $4
          ) - make_interval(secs => $5)
        ORDER BY p.mmsi, p.ts DESC;
        """,
        b["min_lat"],
        b["max_lat"],
        b["min_lon"],
        b["max_lon"],
        max_age_hours * 3600,
    )
    return [_row_to_vessel(r) for r in rows]


async def fetch_data_as_of(bbox: dict[str, float] | None = None) -> datetime | None:
    """Newest AIS observation time, optionally inside ``bbox``.

    "Live" views are anchored to this instead of the wall clock, so a paused
    collector shows its last real picture rather than an empty map.
    """
    pool = await init_pool()
    if bbox is None:
        return await pool.fetchval("SELECT max(ts) FROM ais_positions;")
    return await pool.fetchval(
        "SELECT max(ts) FROM ais_positions WHERE lat BETWEEN $1 AND $2 AND lon BETWEEN $3 AND $4;",
        bbox["min_lat"], bbox["max_lat"], bbox["min_lon"], bbox["max_lon"],
    )


async def fetch_region_stats(boxes: dict[str, dict[str, float]]) -> dict[str, dict[str, Any]]:
    """Position count, vessel count and newest fix for each named box."""
    pool = await init_pool()
    out: dict[str, dict[str, Any]] = {}
    for name, b in boxes.items():
        row = await pool.fetchrow(
            """
            SELECT count(*) AS positions, count(DISTINCT mmsi) AS vessels, max(ts) AS latest
            FROM ais_positions
            WHERE lat BETWEEN $1 AND $2 AND lon BETWEEN $3 AND $4;
            """,
            b["min_lat"], b["max_lat"], b["min_lon"], b["max_lon"],
        )
        out[name] = dict(row)
    return out


async def fetch_vessel_detail(mmsi: int) -> tuple[Vessel, list[TrailPoint]] | None:
    """Return a vessel and its last 6 hours of positions (ascending).

    Returns ``None`` if we have never seen any positions for this MMSI.
    """
    pool = await init_pool()

    async with pool.acquire() as conn:
        latest = await conn.fetchrow(
            """
            SELECT
                p.mmsi,
                p.ts,
                p.lat,
                p.lon,
                p.course,
                p.speed,
                p.heading,
                v.imo,
                v.name,
                v.ship_type,
                v.flag,
                v.destination,
                COALESCE(v.watchlisted, FALSE) AS watchlisted
            FROM ais_positions p
            LEFT JOIN vessels v ON v.mmsi = p.mmsi
            WHERE p.mmsi = $1
            ORDER BY p.ts DESC
            LIMIT 1;
            """,
            mmsi,
        )
        if latest is None:
            return None
        since = latest["ts"] - timedelta(hours=6)

        trail_rows = await conn.fetch(
            """
            SELECT ts, lat, lon
            FROM ais_positions
            WHERE mmsi = $1 AND ts >= $2
            ORDER BY ts ASC;
            """,
            mmsi,
            since,
        )

    vessel = _row_to_vessel(latest)
    trail = [TrailPoint(ts=r["ts"], lat=r["lat"], lon=r["lon"]) for r in trail_rows]
    return vessel, trail


async def fetch_replay_frames(
    start: datetime,
    end: datetime,
    bbox: dict[str, float],
    step_secs: int = 60,
) -> list[tuple[datetime, list[Any]]]:
    """Return binned vessel positions for a time window.

    Positions are bucketed into ``step_secs``-second bins using floor-division
    epoch arithmetic.  For each (mmsi, bin) pair we keep the latest position in
    that bin (``DISTINCT ON ... ORDER BY ts DESC``).  The result is a list of
    ``(bin_ts, rows)`` pairs sorted ascending by ``bin_ts``, ready for the
    replay endpoint to serialise into frames.
    """
    pool = await init_pool()
    rows = await pool.fetch(
        """
        SELECT DISTINCT ON (p.mmsi,
            floor((extract(epoch from p.ts) - extract(epoch from $1::timestamptz))
                  / $7::double precision)::bigint
        )
            p.mmsi,
            p.lat,
            p.lon,
            p.course,
            p.speed,
            p.heading,
            v.name,
            v.ship_type,
            v.flag,
            COALESCE(v.watchlisted, FALSE) AS watchlisted,
            p.ts AS fix_ts,
            floor((extract(epoch from p.ts) - extract(epoch from $1::timestamptz))
                  / $7::double precision)::bigint AS bin_idx,
            to_timestamp(
                extract(epoch from $1::timestamptz)
                + floor((extract(epoch from p.ts) - extract(epoch from $1::timestamptz))
                        / $7::double precision) * $7::double precision
            ) AS bin_ts
        FROM ais_positions p
        LEFT JOIN vessels v ON v.mmsi = p.mmsi
        WHERE p.ts >= $1 AND p.ts < $2
          AND p.lat BETWEEN $3 AND $4
          AND p.lon BETWEEN $5 AND $6
        ORDER BY p.mmsi, bin_idx, p.ts DESC;
        """,
        start,
        end,
        bbox["min_lat"],
        bbox["max_lat"],
        bbox["min_lon"],
        bbox["max_lon"],
        float(step_secs),
    )

    from collections import defaultdict

    buckets: dict[datetime, list[Any]] = defaultdict(list)
    for r in rows:
        buckets[r["bin_ts"]].append(r)
    return sorted(buckets.items())


def _row_to_vessel(row: Any) -> Vessel:
    """Map a joined (positions + vessels) row to the ``Vessel`` wire model."""
    return Vessel(
        mmsi=row["mmsi"],
        imo=row["imo"],
        name=row["name"],
        ship_type=row["ship_type"],
        flag=row["flag"],
        destination=row["destination"],
        lat=row["lat"],
        lon=row["lon"],
        course=row["course"],
        speed=row["speed"],
        heading=row["heading"],
        ts=row["ts"],
        watchlisted=bool(row.get("watchlisted") or False),
    )


# --- Anomaly helpers ---------------------------------------------------------


async def insert_anomaly(
    pool: asyncpg.Pool,
    *,
    mmsi: int,
    type: str,
    severity: str,
    start_ts: datetime | None = None,
    end_ts: datetime | None = None,
    lat: float | None = None,
    lon: float | None = None,
    details: dict[str, Any] | None = None,
) -> int:
    """Insert an anomaly row and return its new id."""
    import json as _json

    details_json = _json.dumps(details) if details else None
    return await pool.fetchval(
        """
        INSERT INTO anomalies (mmsi, type, severity, start_ts, end_ts, lat, lon, details)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8::jsonb)
        RETURNING id;
        """,
        mmsi,
        type,
        severity,
        start_ts,
        end_ts,
        lat,
        lon,
        details_json,
    )


async def fetch_recent_anomalies(
    pool: asyncpg.Pool,
    hours: int = 24,
    limit: int = 100,
    bbox: dict[str, float] | None = None,
) -> list[Any]:
    """Most recent anomalies, watchlisted vessels first, then newest first.

    The window ends at the newest anomaly (in ``bbox`` when given), not at the
    wall clock, so the list stays meaningful when collection is paused.
    """
    b = bbox or {"min_lat": -90.0, "max_lat": 90.0, "min_lon": -180.0, "max_lon": 180.0}
    return await pool.fetch(
        """
        WITH scoped AS (
            SELECT * FROM anomalies
            WHERE lat BETWEEN $1 AND $2 AND lon BETWEEN $3 AND $4
        )
        SELECT
            a.id, a.mmsi, a.type, a.severity,
            a.detected_at, a.start_ts, a.end_ts,
            a.lat, a.lon, a.details,
            v.name
        FROM scoped a
        LEFT JOIN vessels v ON v.mmsi = a.mmsi
        WHERE a.detected_at >= (SELECT max(detected_at) FROM scoped) - make_interval(hours => $5)
        ORDER BY COALESCE(v.watchlisted, FALSE) DESC, a.detected_at DESC
        LIMIT $6;
        """,
        b["min_lat"], b["max_lat"], b["min_lon"], b["max_lon"],
        hours,
        limit,
    )


async def fetch_vessel_anomalies(
    pool: asyncpg.Pool,
    mmsi: int,
    hours: int = 24,
) -> list[Any]:
    since = datetime.now(tz=UTC) - timedelta(hours=hours)
    return await pool.fetch(
        """
        SELECT
            a.id, a.mmsi, a.type, a.severity,
            a.detected_at, a.start_ts, a.end_ts,
            a.lat, a.lon, a.details,
            v.name
        FROM anomalies a
        LEFT JOIN vessels v ON v.mmsi = a.mmsi
        WHERE a.mmsi = $1 AND a.detected_at >= $2
        ORDER BY a.detected_at DESC;
        """,
        mmsi,
        since,
    )


async def upsert_anomaly(
    pool: asyncpg.Pool,
    *,
    mmsi: int,
    type: str,
    severity: str,
    start_ts: datetime | None = None,
    end_ts: datetime | None = None,
    lat: float | None = None,
    lon: float | None = None,
    details: dict[str, Any] | None = None,
    source: str = "rule",
    external_id: str | None = None,
    merge_window: timedelta = timedelta(hours=6),
) -> tuple[int, bool]:
    """Insert an anomaly, or extend the same observed event.

    A continuing condition (a ship still loitering, a gap still open) must be
    one row whose interval moves forward, not a new row every runner cycle.
    External ids are exact identities. AIS gaps are identified by their exact
    start fix. STS observations are identified by partner and bounded interval
    overlap/adjacency. Other rule events require an exact start timestamp.
    Returns ``(id, created)``.
    """
    import json as _json

    details = dict(details or {})
    if details.get("box"):
        details["boxes"] = sorted(set(details.get("boxes", [])) | {details["box"]})
    async with pool.acquire() as conn, conn.transaction():
        participants = [mmsi]
        partner = details.get("partner_mmsi")
        if partner is not None:
            participants.append(int(partner))
        identities = await conn.fetch(
            "SELECT mmsi, imo FROM vessels WHERE mmsi = ANY($1::bigint[]);", participants
        )
        matched = [
            {
                "observed_mmsi": r["mmsi"],
                "observed_imo": r["imo"],
                "entries": [v.model_dump(mode="json") for v in WATCHLIST.matches(r["imo"])],
            }
            for r in identities
            if WATCHLIST.matches(r["imo"])
        ]
        if matched:
            severity = "high"
            details["watchlist_matches"] = matched
            details["priority_reason"] = "Watchlist identifier match; not proof of misconduct"
        details_json = _json.dumps(details) if details else None
        # Serialize even the no-existing-row case; FOR UPDATE alone cannot
        # prevent concurrent runners from inserting duplicate events.
        await conn.execute(
            "SELECT pg_advisory_xact_lock($1, hashtext($2 || ':' || $3));",
            mmsi,
            source,
            type,
        )
        if external_id is not None:
            await conn.execute(
                "SELECT pg_advisory_xact_lock(hashtext($1),hashtext($2))", source, external_id
            )
        candidates = await conn.fetch(
            """
            SELECT id, start_ts, end_ts, details, external_id FROM anomalies
            WHERE source = $3 AND (($4::text IS NOT NULL AND external_id=$4)
                OR ($4::text IS NULL AND mmsi=$1 AND type=$2))
            ORDER BY detected_at DESC
            FOR UPDATE;
            """,
            mmsi,
            type,
            source,
            external_id,
        )
        existing = None
        for candidate in candidates:
            if external_id is not None:
                matches = candidate["external_id"] == external_id
            elif candidate["external_id"] is not None:
                matches = False
            elif type == "ais_gap":
                matches = start_ts is not None and candidate["start_ts"] == start_ts
            elif type in {"sts_proximity", "loitering", "destination_mismatch"}:
                old_details = candidate["details"] or {}
                if isinstance(old_details, str):
                    old_details = _json.loads(old_details)
                old_partner = old_details.get("partner_mmsi")
                new_partner = (details or {}).get("partner_mmsi")
                old_start, old_end = candidate["start_ts"], candidate["end_ts"]
                new_end = end_ts if end_ts is not None else start_ts
                old_end = old_end if old_end is not None else old_start
                same_identity = type in {"loitering", "destination_mismatch"} or (
                    old_partner is not None
                    and new_partner is not None
                    and int(old_partner) == int(new_partner)
                )
                matches = (
                    same_identity
                    and all(t is not None for t in (old_start, old_end, start_ts, new_end))
                    and start_ts <= old_end + merge_window
                    and old_start <= new_end + merge_window
                )
            else:
                matches = start_ts is not None and candidate["start_ts"] == start_ts
            if matches:
                existing = candidate
                break
        if existing is not None:
            old_details = existing["details"] or {}
            if isinstance(old_details, str):
                old_details = _json.loads(old_details)
            # Keep source provenance and all contributing areas when windows overlap.
            merged_details = {**old_details, **details}
            boxes = set(old_details.get("boxes", [])) | set(details.get("boxes", []))
            if old_details.get("box"):
                boxes.add(old_details["box"])
            if boxes:
                merged_details["boxes"] = sorted(boxes)
            details_json = _json.dumps(merged_details)
            await conn.execute(
                """
                UPDATE anomalies SET
                    start_ts = CASE
                        WHEN start_ts IS NULL THEN $2::timestamptz
                        WHEN $2::timestamptz IS NULL THEN start_ts
                        ELSE LEAST(start_ts, $2)
                    END,
                    end_ts = GREATEST(COALESCE(end_ts, $3), COALESCE($3, end_ts)),
                    severity = CASE WHEN $4 = 'high' THEN 'high' ELSE severity END,
                    details = CASE
                        WHEN details IS NOT NULL AND details->>'open' = 'false'
                             AND $5::jsonb->>'open' = 'true' THEN details
                        ELSE COALESCE($5::jsonb, details)
                    END,
                    updated_at = NOW()
                WHERE id = $1;
                """,
                existing["id"],
                start_ts,
                end_ts,
                severity,
                details_json,
            )
            return int(existing["id"]), False
        new_id = await conn.fetchval(
            """
            INSERT INTO anomalies
                (mmsi, type, severity, start_ts, end_ts, lat, lon, details, source, external_id)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8::jsonb, $9, $10)
            RETURNING id;
            """,
            mmsi,
            type,
            severity,
            start_ts,
            end_ts,
            lat,
            lon,
            details_json,
            source,
            external_id,
        )
        return int(new_id), True


async def dedup_check(
    pool: asyncpg.Pool,
    mmsi: int,
    anomaly_type: str,
    window_secs: int = 3600,
) -> int:
    """Return the count of anomalies for mmsi+type in the last window_secs."""
    since = datetime.now(tz=UTC) - timedelta(seconds=window_secs)
    return await pool.fetchval(
        "SELECT COUNT(*) FROM anomalies WHERE mmsi=$1 AND type=$2 AND detected_at >= $3;",
        mmsi,
        anomaly_type,
        since,
    )
