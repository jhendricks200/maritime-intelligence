import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from test_rule_sql import connection as connection
from test_watchlist import sample

from ship_tracker import db, identity
from ship_tracker.watchlist import Watchlist


async def test_late_imo_refresh_removal_and_partner_priority(connection, monkeypatch):
    c = connection
    await c.execute("""ALTER TABLE vessels ADD PRIMARY KEY(mmsi);
        ALTER TABLE vessels ADD COLUMN flag text, ADD COLUMN callsign text,
            ADD COLUMN draught real, ADD COLUMN last_seen timestamptz,
            ADD COLUMN watchlisted boolean NOT NULL DEFAULT FALSE;
        CREATE TEMP TABLE vessel_static_history(mmsi bigint, ts timestamptz, field text,
            old_value text, new_value text);
        CREATE TEMP TABLE anomalies(id bigserial PRIMARY KEY, mmsi bigint,
            type text, severity text, start_ts timestamptz, end_ts timestamptz,
            lat float8, lon float8, details jsonb, source text, external_id text,
            detected_at timestamptz DEFAULT NOW(), updated_at timestamptz DEFAULT NOW());""")

    await c.execute(identity.SCHEMA.replace("CREATE TABLE IF NOT EXISTS", "CREATE TEMP TABLE"))

    class Pool:
        def __getattr__(self, name):
            return getattr(c, name)

        @asynccontextmanager
        async def acquire(self):
            yield c

    pool = Pool()
    monkeypatch.setattr(db, "_pool", pool)
    watch = Watchlist.model_validate(sample())
    monkeypatch.setattr(db, "WATCHLIST", watch)
    # Position arrives first with a different MMSI. Later static IMO establishes match.
    await db.upsert_vessel(mmsi=987654321, name="CHANGED NAME", last_seen=datetime.now(UTC))
    assert not await c.fetchval("SELECT watchlisted FROM vessels WHERE mmsi=987654321")
    await db.upsert_vessel(mmsi=987654321, imo=9074729, last_seen=datetime.now(UTC))
    assert await c.fetchval("SELECT watchlisted FROM vessels WHERE mmsi=987654321")
    await db.upsert_vessel(mmsi=111111111, name="PARTNER", last_seen=datetime.now(UTC))
    event_id, _ = await db.upsert_anomaly(
        pool,
        mmsi=111111111,
        type="sts_proximity",
        severity="medium",
        start_ts=datetime.now(UTC),
        details={"partner_mmsi": 987654321},
    )
    event = await c.fetchrow("SELECT * FROM anomalies WHERE id=$1", event_id)
    assert event["severity"] == "high"
    matched = json.loads(event["details"])["watchlist_matches"][0]
    assert matched["observed_mmsi"] == 987654321
    assert matched["entries"][0]["sources"][0]["url"] == "https://example.org/record"
    # Reused MMSI with contradictory IMO must not trigger a match.
    await db.upsert_vessel(mmsi=123456789, imo=9773421, last_seen=datetime.now(UTC))
    assert not await c.fetchval("SELECT watchlisted FROM vessels WHERE mmsi=123456789")
    from datetime import timedelta

    now = datetime.now(UTC)
    await db.upsert_vessel(mmsi=222222222, imo=9074729, name="NEW NAME", last_seen=now)
    canonical = await c.fetchrow("SELECT * FROM vessel_identities WHERE imo=9074729")
    assert canonical["current_mmsi"] == 222222222 and canonical["current_name"] == "NEW NAME"
    await db.upsert_vessel(
        mmsi=987654321, imo=9074729, name="OLD NAME", last_seen=now - timedelta(hours=1)
    )
    canonical = await c.fetchrow("SELECT * FROM vessel_identities WHERE imo=9074729")
    assert canonical["current_mmsi"] == 222222222 and canonical["current_name"] == "NEW NAME"
    await db.insert_position(ts=now, mmsi=222222222, lat=26, lon=56)
    assert await c.fetchval("SELECT imo FROM ais_positions WHERE mmsi=222222222") == 9074729
    monkeypatch.setattr(db, "WATCHLIST", Watchlist.model_validate({**sample(), "vessels": []}))
    await db.refresh_watchlist_flags(c)
    assert not await c.fetchval("SELECT bool_or(watchlisted) FROM vessels")


async def test_conflicting_same_timestamp_does_not_split_identity(connection):
    c = connection
    await c.execute(identity.SCHEMA.replace("CREATE TABLE IF NOT EXISTS", "CREATE TEMP TABLE"))
    now = datetime.now(UTC)
    await identity.record_identity(c, mmsi=123456789, imo=9074729, name="FIRST", ts=now)
    await identity.record_identity(c, mmsi=123456789, imo=9773421, name="CONFLICT", ts=now)
    rows = await c.fetch("SELECT imo,current_mmsi,current_name FROM vessel_identities")
    assert [dict(row) for row in rows] == [
        {"imo": 9074729, "current_mmsi": 123456789, "current_name": "FIRST"}
    ]
    assert await c.fetchval("SELECT imo FROM ais_identity_observations") == 9074729
