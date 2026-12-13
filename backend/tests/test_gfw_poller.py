import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import pytest
from test_rule_sql import connection as connection

from ship_tracker.gfw import GFWError, SarDetection
from ship_tracker.gfw_poller import SCHEMA, event_anomaly, poll_scope, scopes, store_sar

NOW = datetime(2026, 9, 19, tzinfo=UTC)
EVENT = {
    "id": "event-1",
    "type": "loitering",
    "start": "2026-09-01T00:00:00Z",
    "end": "2026-09-02T00:00:00Z",
    "position": {"lat": 25.5, "lon": 56.8},
    "vessel": {"id": "v-1", "ssvid": "123456789", "type": "tanker"},
}


class Client:
    def __init__(self, rows=None, error=None):
        self.responses = []
        self.rows = rows if rows is not None else [EVENT]
        self.error = error
        self.calls = 0

    async def events(self, *args, **kwargs):
        self.calls += 1
        if self.error:
            raise self.error
        self.responses.append({"response": {"entries": self.rows}})
        return self.rows

    async def search_vessels(self, *args, **kwargs):
        assert kwargs["limit"] <= 50
        return [{"id": "wrong-imo", "imo": 1111111}]


class Pool:
    def __init__(self, conn):
        self.conn = conn

    def __getattr__(self, name):
        return getattr(self.conn, name)

    @asynccontextmanager
    async def acquire(self):
        yield self.conn


async def prepare(c):
    await c.execute("""CREATE TEMP TABLE anomalies(id bigserial PRIMARY KEY,mmsi bigint NOT NULL,
        type text,severity text,start_ts timestamptz,end_ts timestamptz,lat float8,lon float8,
        details jsonb,source text,external_id text,updated_at timestamptz DEFAULT NOW());
        CREATE UNIQUE INDEX ON anomalies(source,external_id) WHERE external_id IS NOT NULL;""")
    await c.execute(SCHEMA.replace("CREATE TABLE IF NOT EXISTS", "CREATE TEMP TABLE"))
    return Pool(c)


async def test_repoll_and_restart_deduplicate_and_refresh_provider_corrections(connection):
    pool = await prepare(connection)
    client = Client()
    args = ("events:box:fujairah_opl", "box:fujairah_opl", {}, None)
    await poll_scope(pool, client, *args, now=NOW)
    assert await pool.fetchval("SELECT count(*) FROM anomalies") == 1
    assert await pool.fetchval("SELECT count(*) FROM gfw_responses") == 1
    await poll_scope(pool, client, *args, now=NOW + timedelta(hours=1))
    assert client.calls == 1  # Persisted schedule survives a new client/runner.
    changed = {**EVENT, "position": {"lat": 25.6, "lon": 56.9}}
    await poll_scope(pool, Client([changed]), *args, now=NOW + timedelta(hours=7))
    assert await pool.fetchval("SELECT count(*) FROM anomalies") == 1
    assert await pool.fetchval("SELECT lat FROM anomalies") == 25.6
    assert json.loads(await pool.fetchval("SELECT raw FROM gfw_events")) == changed
    state = await pool.fetchrow("SELECT * FROM poll_state")
    assert state["last_success"] == NOW + timedelta(hours=7)


async def test_error_and_invalid_records_never_advance_checkpoint(connection):
    pool = await prepare(connection)
    args = ("events:box:fujairah_opl", "box:fujairah_opl", {}, None)
    await poll_scope(pool, Client(), *args, now=NOW)
    later = NOW + timedelta(hours=7)
    await poll_scope(pool, Client(error=GFWError("page limit")), *args, now=later)
    assert await pool.fetchval("SELECT last_success FROM poll_state") == NOW
    bad = {**EVENT, "start": "unparseable"}
    await poll_scope(pool, Client([bad]), *args, now=later + timedelta(minutes=11))
    assert await pool.fetchval("SELECT last_success FROM poll_state") == NOW
    assert await pool.fetchval("SELECT validation_error FROM gfw_events")
    assert await pool.fetchval("SELECT validation_errors FROM poll_state") == 1
    assert json.loads(await pool.fetchval("SELECT raw FROM gfw_events"))["start"] == "unparseable"


async def test_unresolved_imo_does_not_make_global_event_query(connection):
    pool = await prepare(connection)
    client = Client()
    await poll_scope(pool, client, "events:imo:9180281", "imo:9180281", None, 9180281, now=NOW)
    assert client.calls == 0
    assert await pool.fetchval("SELECT last_success FROM poll_state") is None
    assert "No exact IMO" in await pool.fetchval("SELECT last_error FROM poll_state")


async def test_sar_cells_preserve_precision_and_deduplicate_across_boxes(connection):
    pool = await prepare(connection)
    cell = SarDetection(
        25.5,
        56.8,
        "2026-09-01 10:00",
        2,
        False,
        raw={"dataset": "sar:v1", "record": {"detections": 2}},
    )
    await store_sar(pool, [cell], "box:hormuz")
    await store_sar(pool, [cell], "box:fujairah_opl")
    row = await pool.fetchrow("SELECT * FROM sar_detections")
    assert await pool.fetchval("SELECT count(*) FROM sar_detections") == 1
    assert row["precision"] == "grid_cell_summary" and row["detections"] == 2
    assert set(row["scopes"]) == {"box:hormuz", "box:fujairah_opl"}
    assert await pool.fetchval("SELECT count(*) FROM anomalies") == 0


def test_unknown_mmsi_remains_null_and_invalid_time_is_not_fabricated():
    assert event_anomaly({**EVENT, "vessel": {}}, "box:test")[1] is None
    with pytest.raises(ValueError):
        event_anomaly({**EVENT, "start": "2026-09-01"}, "box:test")
    with pytest.raises(ValueError):
        event_anomaly({**EVENT, "position": {"lat": float("nan"), "lon": 56}}, "box:test")


def test_kerch_remains_inactive():
    assert not any("kerch" in scope[0] for scope in scopes())


async def test_filters_retain_raw_and_watchlist_exception(connection):
    from ship_tracker.gfw_poller import store_events

    pool = await prepare(connection)
    fishing = {**EVENT, "vessel": {**EVENT["vessel"], "type": "fishing"}}
    await poll_scope(pool, Client([fishing]), "events:box:test", "box:test", {}, None, now=NOW)
    assert await pool.fetchval("SELECT count(*) FROM anomalies") == 0
    assert await pool.fetchval("SELECT count(*) FROM gfw_events") == 1
    assert await pool.fetchval("SELECT count(*) FROM gfw_responses") == 1
    await store_events(pool, [fishing], "imo:9180281", {"v-1": [{"imo": 9180281}]})
    assert await pool.fetchval("SELECT severity FROM anomalies") == "high"
    await pool.execute(
        "INSERT INTO exclusion_zones(geom) VALUES(ST_GeogFromText('POLYGON((56 25,57 25,57 26,56 26,56 25))'))"
    )
    await store_events(pool, [fishing], "imo:9180281", {"v-1": [{"imo": 9180281}]})
    assert (
        json.loads(await pool.fetchval("SELECT details FROM anomalies"))["suppression_reason"]
        == "anchorage_exclusion"
    )
    await store_events(pool, [{**EVENT, "id": "encounter", "type": "encounter"}], "box:test", {})
    assert await pool.fetchval("SELECT count(*) FROM anomalies") == 1
