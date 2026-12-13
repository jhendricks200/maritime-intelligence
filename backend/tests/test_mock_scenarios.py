from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

from ship_tracker import mock_scenarios as mock


def test_mock_history_spans_rules_and_silent_vessel_stops_early():
    now = datetime.now(UTC)
    stopped, silent, a, b, _ = mock.SCENARIOS
    assert (now - mock.history_times(stopped, now)[0]) >= timedelta(hours=3)
    assert mock.history_times(silent, now)[-1] == now - timedelta(hours=2)
    assert a.history_minutes >= 60 and b.history_minutes >= 60
    assert all(s.name.startswith("MOCK ") for s in mock.SCENARIOS)


async def test_silent_scenario_is_not_refreshed(monkeypatch):
    insert, upsert = AsyncMock(), AsyncMock()
    monkeypatch.setattr(mock.db, "insert_position", insert)
    monkeypatch.setattr(mock.db, "upsert_vessel", upsert)
    await mock.tick_scenarios(datetime.now(UTC))
    assert 999000002 not in [c.kwargs["mmsi"] for c in insert.await_args_list]
    assert len(insert.await_args_list) == 4
