from datetime import timedelta

import pytest
from test_rule_sql import BOX, fix, vessel
from test_rule_sql import connection as connection
from test_watchlist import sample

from ship_tracker.anomalies import reappearance
from ship_tracker.anomalies.ais_gap import check_ais_gap
from ship_tracker.anomalies.loitering import check_loitering
from ship_tracker.anomalies.sts_proximity import check_sts_proximity
from ship_tracker.watchlist import Watchlist


async def test_tanker_loitering_strict_24_hours(connection):
    c = connection
    now = await c.fetchval("SELECT NOW()-INTERVAL '1 second'")
    await vessel(c, 1)
    for minutes in range(0, 1441, 10):
        await fix(c, 1, now - timedelta(minutes=minutes))
    opts = dict(min_hours=24, tankers_only=True)
    since = now - timedelta(hours=26)
    assert await check_loitering(c, BOX, since, **opts) == []
    await fix(c, 1, now - timedelta(minutes=1450))
    assert len(await check_loitering(c, BOX, since, **opts)) == 1
    await c.execute("UPDATE vessels SET ship_type='cargo'")
    assert await check_loitering(c, BOX, since, **opts) == []


async def test_tanker_proximity_200m_over_3h(connection):
    c = connection
    now = await c.fetchval("SELECT NOW()-INTERVAL '1 second'")
    for mmsi in (1, 2):
        await vessel(c, mmsi)
        for minutes in range(0, 181, 5):
            await fix(c, mmsi, now - timedelta(minutes=minutes), lon=56.5 + mmsi * 0.0005)
    opts = dict(distance_m=200, min_duration_min=180, tankers_only=True, exclude_zones=False)
    since = now - timedelta(hours=4)
    assert await check_sts_proximity(c, BOX, since, **opts) == []
    for mmsi in (1, 2):
        await fix(c, mmsi, now - timedelta(minutes=185), lon=56.5 + mmsi * 0.0005)
    assert len(await check_sts_proximity(c, BOX, since, **opts)) == 2
    await c.execute(f"UPDATE ais_positions SET lon=56.51,geom={c.point_sql('56.51')} WHERE mmsi=2")
    assert await check_sts_proximity(c, BOX, since, **opts) == []


async def test_tanker_gap_over_12h_with_coverage(connection):
    c = connection
    now = await c.fetchval("SELECT NOW()-INTERVAL '1 second'")
    await vessel(c, 1)
    await vessel(c, 2)
    await fix(c, 1, now - timedelta(hours=13))
    await fix(c, 2, now)
    opts = dict(gap_minutes=720, tankers_only=True, lookback_hours=180 * 24)
    assert len(await check_ais_gap(c, BOX, now - timedelta(hours=3), **opts)) == 1
    await c.execute("UPDATE vessels SET ship_type='cargo' WHERE mmsi=1")
    assert await check_ais_gap(c, BOX, now - timedelta(hours=3), **opts) == []


@pytest.mark.parametrize("hours,expected", [(72, 0), (73, 1)])
async def test_reappearance_crosses_mmsi_and_reports_outside_boxes(
    connection, monkeypatch, hours, expected
):
    c = connection
    now = await c.fetchval("SELECT NOW()-INTERVAL '1 second'")
    monkeypatch.setattr(reappearance, "WATCHLIST", Watchlist.model_validate(sample()))
    await fix(c, 1, now - timedelta(hours=hours))
    await fix(c, 2, now, lon=0)
    await c.execute("UPDATE ais_positions SET imo=9074729")
    rows = await reappearance.check_reappearance(c, now - timedelta(hours=3))
    assert len(rows) == expected
    if rows:
        assert rows[0]["mmsi"] == 2 and rows[0]["details"]["previous_mmsi"] == 1
        assert rows[0]["details"]["outside_configured_boxes"]
        assert rows[0]["details"]["boxes"] == []
        assert rows[0]["details"]["cohorts"] == ["test"]


async def test_first_observation_is_not_a_reappearance(connection, monkeypatch):
    c = connection
    now = await c.fetchval("SELECT NOW()-INTERVAL '1 second'")
    monkeypatch.setattr(reappearance, "WATCHLIST", Watchlist.model_validate(sample()))
    await fix(c, 1, now)
    await c.execute("UPDATE ais_positions SET imo=9074729")
    assert await reappearance.check_reappearance(c, now - timedelta(hours=3)) == []


async def test_reappearance_inside_box_has_area_name(connection, monkeypatch):
    c = connection
    now = await c.fetchval("SELECT NOW()-INTERVAL '1 second'")
    monkeypatch.setattr(reappearance, "WATCHLIST", Watchlist.model_validate(sample()))
    await fix(c, 1, now - timedelta(hours=80))
    await fix(c, 2, now)
    await c.execute("UPDATE ais_positions SET imo=9074729")
    rows = await reappearance.check_reappearance(c, now - timedelta(hours=3))
    assert rows[0]["details"]["boxes"] == ["hormuz"]
    assert rows[0]["lat"] == 26.0 and rows[0]["lon"] == 56.5


async def test_reappearance_is_idempotent_even_with_changed_mmsi(connection, monkeypatch):
    from contextlib import asynccontextmanager

    from ship_tracker import db

    c = connection
    await c.execute("""CREATE TEMP TABLE anomalies (
        id bigserial PRIMARY KEY, mmsi bigint, type text, severity text,
        start_ts timestamptz, end_ts timestamptz, lat float8, lon float8,
        details jsonb, source text, external_id text,
        detected_at timestamptz DEFAULT NOW(), updated_at timestamptz DEFAULT NOW(),
        UNIQUE(source,external_id))""")

    class Pool:
        @asynccontextmanager
        async def acquire(self):
            yield c

    now = await c.fetchval("SELECT NOW()")
    args = dict(
        type="watchlist_reappearance",
        severity="high",
        start_ts=now - timedelta(hours=80),
        end_ts=now,
        external_id="reappearance:fixture",
    )
    first = await db.upsert_anomaly(Pool(), mmsi=1, **args)
    second = await db.upsert_anomaly(Pool(), mmsi=2, **args)
    assert first == (second[0], True) and second[1] is False
    assert await c.fetchval("SELECT count(*) FROM anomalies") == 1


async def test_runner_applies_policy_only_to_requested_boxes(monkeypatch):
    from unittest.mock import AsyncMock

    from ship_tracker.anomalies import runner

    monkeypatch.setattr(
        runner,
        "BOXES",
        {
            name: {"name": name}
            for name in (
                "hormuz",
                "fujairah_opl",
                "malaysia_eopl",
                "kerch_approaches",
                "laconian_gulf",
            )
        },
    )
    checks = {}
    for name in ("check_reappearance", "check_loitering", "check_ais_gap", "check_sts_proximity"):
        checks[name] = AsyncMock(return_value=[])
        monkeypatch.setattr(runner, name, checks[name])
    await runner._run_cycle(object())
    checks["check_reappearance"].assert_awaited_once()
    for name in ("check_loitering", "check_ais_gap", "check_sts_proximity"):
        calls = checks[name].await_args_list
        assert [call.args[1]["name"] for call in calls] == ["fujairah_opl", "malaysia_eopl"]
        assert all(call.kwargs["tankers_only"] for call in calls)
    assert checks["check_loitering"].await_args.kwargs["min_hours"] == 24
    assert checks["check_ais_gap"].await_args.kwargs["gap_minutes"] == 720
    assert checks["check_sts_proximity"].await_args.kwargs["distance_m"] == 200
    assert checks["check_sts_proximity"].await_args.kwargs["min_duration_min"] == 180
