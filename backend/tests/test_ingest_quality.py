from unittest.mock import AsyncMock

import pytest

from ship_tracker import ingest


@pytest.mark.parametrize("value", [float("nan"), float("inf"), 10**100, "bad", None])
def test_bad_timestamp_is_not_replaced_with_now(value):
    assert ingest._parse_ts(value) is None


@pytest.mark.asyncio
async def test_unknown_motion_values_do_not_become_evidence(monkeypatch):
    insert = AsyncMock()
    monkeypatch.setattr(ingest.db, "insert_position", insert)
    monkeypatch.setattr(ingest.db, "upsert_vessel", AsyncMock())
    await ingest._handle_aisstream_message(
        {
            "MessageType": "PositionReport",
            "MetaData": {"MMSI": 123456789, "time_utc": "2026-09-19T00:00:00Z"},
            "Message": {
                "PositionReport": {
                    "Latitude": 26,
                    "Longitude": 56,
                    "Sog": float("nan"),
                    "Cog": -1,
                    "TrueHeading": 511,
                }
            },
        },
        AsyncMock(),
    )
    assert insert.await_args.kwargs["speed"] is None
    assert insert.await_args.kwargs["course"] is None
    assert insert.await_args.kwargs["heading"] is None
