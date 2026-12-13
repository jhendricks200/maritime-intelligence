from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import pytest

from ship_tracker.db import upsert_anomaly


class MemoryConnection:
    def __init__(self, rows):
        self.rows = rows
        self.update_sql = ""
        self.update_args = None

    @asynccontextmanager
    async def transaction(self):
        yield

    async def fetch(self, query, *args):
        if "FROM vessels" in query:
            return []
        mmsi, anomaly_type, source, external_id = args
        return [
            row
            for row in self.rows
            if row["source"] == source
            and (
                row["external_id"] == external_id
                if external_id is not None
                else row["mmsi"] == mmsi and row["type"] == anomaly_type
            )
        ]

    async def execute(self, query, *args):
        if "UPDATE anomalies" in query:
            self.update_sql = query
            self.update_args = args

    async def fetchval(self, query, *args):
        row_id = max((r["id"] for r in self.rows), default=0) + 1
        self.rows.append(
            {
                "id": row_id,
                "mmsi": args[0],
                "type": args[1],
                "source": args[8],
                "external_id": args[9],
                "start_ts": args[3],
                "end_ts": args[4],
                "details": args[7],
            }
        )
        return row_id


class MemoryPool:
    def __init__(self, rows=()):
        self.conn = MemoryConnection(list(rows))

    @asynccontextmanager
    async def acquire(self):
        yield self.conn


NOW = datetime(2026, 9, 19, tzinfo=UTC)


def row(
    row_id,
    *,
    kind="sts_proximity",
    source="rule",
    start=NOW,
    end=NOW,
    details=None,
    external_id=None,
):
    return {
        "id": row_id,
        "mmsi": 123,
        "type": kind,
        "source": source,
        "start_ts": start,
        "end_ts": end,
        "details": details or {},
        "external_id": external_id,
    }


@pytest.mark.asyncio
async def test_sts_events_only_merge_for_same_partner_and_bounded_adjacent_interval():
    pool = MemoryPool(
        [
            row(
                1,
                start=NOW + timedelta(minutes=20),
                end=NOW + timedelta(minutes=45),
                details={"partner_mmsi": 456},
            ),
            row(2, details={"partner_mmsi": 789}),
        ]
    )
    result = await upsert_anomaly(
        pool,
        mmsi=123,
        type="sts_proximity",
        severity="medium",
        start_ts=NOW + timedelta(minutes=20),
        end_ts=NOW + timedelta(hours=1),
        details={"partner_mmsi": 456},
        merge_window=timedelta(minutes=30),
    )
    assert result == (1, False)
    assert pool.conn.update_args[1:3] == (NOW + timedelta(minutes=20), NOW + timedelta(hours=1))

    distant = MemoryPool([row(3, details={"partner_mmsi": 456})])
    result = await upsert_anomaly(
        distant,
        mmsi=123,
        type="sts_proximity",
        severity="medium",
        start_ts=NOW + timedelta(hours=3),
        end_ts=NOW + timedelta(hours=4),
        details={"partner_mmsi": 456},
        merge_window=timedelta(minutes=30),
    )
    assert result == (4, True)


@pytest.mark.asyncio
async def test_ais_gaps_require_exact_start_and_external_ids_require_exact_match():
    pool = MemoryPool([row(1, kind="ais_gap", start=NOW, end=None)])
    result = await upsert_anomaly(
        pool,
        mmsi=123,
        type="ais_gap",
        severity="medium",
        start_ts=NOW + timedelta(minutes=5),
    )
    assert result == (2, True)

    external = MemoryPool([row(3, kind="gfw_gap", source="gfw", external_id="event-1")])
    result = await upsert_anomaly(
        external,
        mmsi=123,
        type="gfw_gap",
        severity="medium",
        start_ts=NOW,
        source="gfw",
        external_id="event-2",
    )
    assert result == (4, True)


@pytest.mark.asyncio
async def test_loitering_windows_merge_only_when_the_observation_intervals_touch():
    pool = MemoryPool(
        [row(1, kind="loitering", start=NOW, end=NOW + timedelta(hours=2), details={})]
    )
    result = await upsert_anomaly(
        pool,
        mmsi=123,
        type="loitering",
        severity="medium",
        start_ts=NOW + timedelta(hours=1),
        end_ts=NOW + timedelta(hours=3),
        details={},
        merge_window=timedelta(minutes=15),
    )
    assert result == (1, False)

    separate = MemoryPool(
        [row(1, kind="loitering", start=NOW, end=NOW + timedelta(hours=2), details={})]
    )
    result = await upsert_anomaly(
        separate,
        mmsi=123,
        type="loitering",
        severity="medium",
        start_ts=NOW + timedelta(hours=3),
        end_ts=NOW + timedelta(hours=4),
        details={},
        merge_window=timedelta(minutes=15),
    )
    assert result == (2, True)


@pytest.mark.asyncio
async def test_merge_update_preserves_interval_extent_and_closed_gap_details():
    pool = MemoryPool(
        [row(1, kind="ais_gap", start=NOW, end=NOW + timedelta(hours=1), details={"open": False})]
    )
    await upsert_anomaly(
        pool,
        mmsi=123,
        type="ais_gap",
        severity="high",
        start_ts=NOW,
        end_ts=None,
        details={"open": True, "gap_minutes": 90},
    )
    sql = pool.conn.update_sql
    assert "LEAST(start_ts, $2)" in sql
    assert "details->>'open' = 'false'" in sql
    assert pool.conn.update_args[1] == NOW
