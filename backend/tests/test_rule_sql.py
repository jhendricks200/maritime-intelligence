"""SQL regression fixtures on PostgreSQL, preferably with real PostGIS.

Set TEST_POSTGIS_DATABASE_URL for real geography-backed coverage. TEST_DATABASE_URL
retains a planar compatibility mode for local query-semantic checks. All objects
are connection-local and rolled back.
"""

import os
import re
from datetime import timedelta

import asyncpg
import pytest
import pytest_asyncio

from ship_tracker.anomalies.destination_mismatch import check_destination_mismatch
from ship_tracker.anomalies.loitering import check_loitering
from ship_tracker.anomalies.sts_proximity import check_sts_proximity

BOX = dict(min_lat=24.5, max_lat=27.0, min_lon=55.5, max_lon=58.5)


@pytest_asyncio.fixture
async def connection():
    postgis_url = os.getenv("TEST_POSTGIS_DATABASE_URL")
    planar_url = os.getenv("TEST_DATABASE_URL")
    url = postgis_url or planar_url or os.getenv("DATABASE_URL")
    if not url:
        pytest.skip("TEST_POSTGIS_DATABASE_URL or TEST_DATABASE_URL not set")
    try:
        conn = await asyncpg.connect(url)
    except (OSError, asyncpg.PostgresError) as exc:
        if postgis_url:
            raise
        pytest.skip(f"TEST_DATABASE_URL is unreachable: {exc}")
    real_postgis = bool(postgis_url or not planar_url)
    tx = conn.transaction(isolation="repeatable_read")
    await tx.start()
    if real_postgis:
        await conn.execute("""
            SET LOCAL search_path TO pg_temp, public;
            CREATE TEMP TABLE vessels(mmsi bigint, ship_type text, destination text, name text, imo bigint);
            CREATE TEMP TABLE ais_positions(mmsi bigint, ts timestamptz, lat float8,
                lon float8, speed float8, course float8, nav_status int,
                geom geography(Point,4326), imo bigint, heading smallint);
            CREATE TEMP TABLE exclusion_zones(geom geography(Polygon,4326), active boolean DEFAULT TRUE);
        """)
    else:
        await conn.execute("""
            CREATE TEMP TABLE vessels(mmsi bigint, ship_type text, destination text, name text, imo bigint);
            CREATE TEMP TABLE ais_positions(mmsi bigint, ts timestamptz, lat float8,
                lon float8, speed float8, course float8, nav_status int, geom point, imo bigint, heading smallint);
            CREATE TEMP TABLE exclusion_zones(geom point, active boolean DEFAULT TRUE);
            SET LOCAL search_path TO pg_temp, public;
            CREATE DOMAIN pg_temp.geography AS point;
            CREATE FUNCTION pg_temp.ST_MakePoint(float8,float8) RETURNS point
                LANGUAGE SQL IMMUTABLE AS 'SELECT point($1,$2)';
            CREATE FUNCTION pg_temp.ST_SetSRID(point,int) RETURNS point
                LANGUAGE SQL IMMUTABLE AS 'SELECT $1';
            CREATE FUNCTION pg_temp.ST_Distance(point,point) RETURNS float8
                LANGUAGE SQL IMMUTABLE AS 'SELECT ($1 <-> $2) * 111000';
            CREATE FUNCTION pg_temp.ST_DWithin(point,point,float8) RETURNS boolean
                LANGUAGE SQL IMMUTABLE AS 'SELECT ($1 <-> $2) * 111000 <= $3';
            CREATE FUNCTION pg_temp.ST_Intersects(point,point) RETURNS boolean
                LANGUAGE SQL IMMUTABLE AS 'SELECT ($1 <-> $2) < 0.001';
        """)
    try:

        class SpatialConnection:
            def __getattr__(self, name):
                return getattr(conn, name)

            async def fetch(self, query, *args):
                # PostgreSQL deliberately excludes pg_temp from function lookup.
                if not real_postgis:
                    query = re.sub(r"\b(ST_\w+)\(", r"pg_temp.\1(", query)
                return await conn.fetch(query, *args)

            async def execute(self, query, *args):
                if not real_postgis:
                    query = re.sub(r"\b(ST_\w+)\(", r"pg_temp.\1(", query)
                return await conn.execute(query, *args)

            def point_sql(self, lon="$3", lat="26.0"):
                if real_postgis:
                    return f"ST_SetSRID(ST_MakePoint({lon},{lat}),4326)::geography"
                return f"point({lon},{lat})"

            @property
            def real_postgis(self):
                return real_postgis

        yield SpatialConnection()
    finally:
        await tx.rollback()
        await conn.close()


async def vessel(conn, mmsi):
    await conn.execute(
        "INSERT INTO vessels(mmsi,ship_type,destination,name) VALUES ($1,'tanker','UNKNOWN','fixture')",
        mmsi,
    )


async def fix(conn, mmsi, ts, speed=0.2, lon=56.5):
    await conn.execute(
        f"""INSERT INTO ais_positions(mmsi,ts,lat,lon,speed,course,nav_status,geom)
        VALUES ($1,$2,26.0,$3,$4,90,0,{conn.point_sql()})""",
        mmsi,
        ts,
        lon,
        speed,
    )


@pytest.mark.asyncio
async def test_loiter_requires_continuous_recent_slow_track(connection):
    c = connection
    now = await c.fetchval("SELECT NOW() - INTERVAL '1 second'")
    await vessel(c, 1)
    for minutes in range(0, 141, 10):
        await fix(c, 1, now - timedelta(minutes=minutes))
    since = now - timedelta(hours=3)
    assert len(await check_loitering(c, BOX, since)) == 1
    await fix(c, 1, now + timedelta(milliseconds=1), speed=8)
    assert await check_loitering(c, BOX, since) == []


@pytest.mark.asyncio
async def test_sparse_fixes_do_not_establish_two_hours_loitering(connection):
    c = connection
    now = await c.fetchval("SELECT NOW() - INTERVAL '1 second'")
    await vessel(c, 1)
    for minutes in (0, 70, 140):
        await fix(c, 1, now - timedelta(minutes=minutes))
    assert await check_loitering(c, BOX, now - timedelta(hours=3)) == []


@pytest.mark.asyncio
async def test_sts_requires_synchronized_continuous_proximity(connection):
    c = connection
    now = await c.fetchval("SELECT NOW() - INTERVAL '1 second'")
    for mmsi in (1, 2):
        await vessel(c, mmsi)
        for minutes in range(0, 46, 5):
            await fix(c, mmsi, now - timedelta(minutes=minutes), lon=56.5 + mmsi * 0.001)
    since = now - timedelta(hours=3)
    assert len(await check_sts_proximity(c, BOX, since)) == 2
    # Both passed the same location earlier, but were separated during the interval.
    await c.execute(
        f"UPDATE ais_positions SET geom={c.point_sql('57', '26')},lon=57 WHERE mmsi=2 AND ts < $1 AND ts > $2",
        now - timedelta(minutes=10),
        now - timedelta(minutes=40),
    )
    assert await check_sts_proximity(c, BOX, since) == []


@pytest.mark.asyncio
async def test_destination_uses_latest_fix_even_after_stopping(connection):
    c = connection
    now = await c.fetchval("SELECT NOW() - INTERVAL '1 second'")
    await vessel(c, 1)
    await fix(c, 1, now - timedelta(minutes=5), speed=10)
    await fix(c, 1, now, speed=0)
    assert await check_destination_mismatch(c, BOX, now - timedelta(hours=3)) == []


@pytest.mark.asyncio
async def test_destination_flags_recent_underway_vessel_with_void_destination(connection):
    c = connection
    now = await c.fetchval("SELECT NOW() - INTERVAL '1 second'")
    await vessel(c, 1)
    await fix(c, 1, now, speed=6.5)
    result = await check_destination_mismatch(c, BOX, now - timedelta(hours=3))
    assert len(result) == 1
    assert result[0]["type"] == "destination_mismatch"


@pytest.mark.asyncio
async def test_loiter_excludes_postgis_anchorage_polygon(connection):
    c = connection
    if not c.real_postgis:
        pytest.skip("anchorage polygon coverage requires TEST_POSTGIS_DATABASE_URL")
    now = await c.fetchval("SELECT NOW() - INTERVAL '1 second'")
    await vessel(c, 1)
    await c.execute("""INSERT INTO exclusion_zones
        VALUES (ST_MakeEnvelope(56.49,25.99,56.51,26.01,4326)::geography)""")
    for minutes in range(0, 141, 10):
        await fix(c, 1, now - timedelta(minutes=minutes), lon=56.5)
    assert await check_loitering(c, BOX, now - timedelta(hours=3)) == []


@pytest.mark.asyncio
async def test_merge_sql_preserves_closed_gap_and_partner_identity(connection):
    import json
    from contextlib import asynccontextmanager

    from ship_tracker.db import upsert_anomaly

    c = connection
    await c.execute("""CREATE TEMP TABLE anomalies (
        id bigserial PRIMARY KEY, mmsi bigint, type text, severity text,
        start_ts timestamptz, end_ts timestamptz, lat float8, lon float8,
        details jsonb, source text, external_id text,
        detected_at timestamptz DEFAULT NOW(), updated_at timestamptz DEFAULT NOW())""")

    class Pool:
        @asynccontextmanager
        async def acquire(self):
            yield c

    pool = Pool()
    now = await c.fetchval("SELECT NOW()")
    gap = dict(mmsi=123, type="ais_gap", severity="medium", start_ts=now)
    first, _ = await upsert_anomaly(pool, **gap, details={"open": True})
    assert await upsert_anomaly(
        pool, **gap, end_ts=now + timedelta(hours=1), details={"open": False}
    ) == (first, False)
    assert await upsert_anomaly(pool, **gap, details={"open": True}) == (first, False)
    r = await c.fetchrow("SELECT * FROM anomalies WHERE id=$1", first)
    assert r["end_ts"] == now + timedelta(hours=1)
    assert json.loads(r["details"])["open"] is False
    sts = dict(
        mmsi=123,
        type="sts_proximity",
        severity="medium",
        start_ts=now,
        end_ts=now + timedelta(minutes=40),
    )
    a, _ = await upsert_anomaly(pool, **sts, details={"partner_mmsi": 456})
    b, created = await upsert_anomaly(pool, **sts, details={"partner_mmsi": 789})
    assert created and a != b
    assert await upsert_anomaly(pool, **sts, details={"partner_mmsi": 456}) == (a, False)


@pytest.mark.asyncio
async def test_open_gap_requires_recent_local_coverage(connection):
    from ship_tracker.anomalies.ais_gap import check_ais_gap

    c = connection
    now = await c.fetchval("SELECT NOW() - INTERVAL '1 second'")
    await fix(c, 1, now - timedelta(hours=2))
    await fix(c, 2, now - timedelta(minutes=5), lon=56.501)
    result = await check_ais_gap(c, BOX, now - timedelta(hours=3))
    assert len(result) == 1 and result[0]["details"]["open"] is True
    await c.execute(f"UPDATE ais_positions SET geom={c.point_sql('58', '26')},lon=58 WHERE mmsi=2")
    assert await check_ais_gap(c, BOX, now - timedelta(hours=3)) == []


@pytest.mark.asyncio
async def test_partner_movement_between_primary_reports_breaks_proximity(connection):
    c = connection
    now = await c.fetchval("SELECT NOW() - INTERVAL '1 second'")
    for mmsi in (1, 2):
        await vessel(c, mmsi)
        for minutes in range(0, 46, 5):
            await fix(c, mmsi, now - timedelta(minutes=minutes))
    await fix(c, 2, now - timedelta(minutes=17), speed=10)
    assert await check_sts_proximity(c, BOX, now - timedelta(hours=3)) == []


@pytest.mark.asyncio
async def test_ongoing_undeclared_destination_extends_one_row(connection):
    from contextlib import asynccontextmanager

    from ship_tracker.db import upsert_anomaly

    c = connection
    await c.execute("""CREATE TEMP TABLE anomalies (
        id bigserial PRIMARY KEY, mmsi bigint, type text, severity text,
        start_ts timestamptz, end_ts timestamptz, lat float8, lon float8,
        details jsonb, source text, external_id text,
        detected_at timestamptz DEFAULT NOW(), updated_at timestamptz DEFAULT NOW())""")

    class Pool:
        @asynccontextmanager
        async def acquire(self):
            yield c

    now = await c.fetchval("SELECT NOW()")
    kwargs = dict(
        mmsi=999000005,
        type="destination_mismatch",
        severity="low",
        merge_window=timedelta(minutes=15),
    )
    first, _ = await upsert_anomaly(Pool(), **kwargs, start_ts=now, end_ts=now)
    later = now + timedelta(minutes=1)
    assert await upsert_anomaly(Pool(), **kwargs, start_ts=later, end_ts=later) == (first, False)
    assert await c.fetchval("SELECT count(*) FROM anomalies") == 1
