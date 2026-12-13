"""Unit tests for the GFW client using a mocked httpx transport."""

from __future__ import annotations

import json
from datetime import date

import httpx
import pytest

from ship_tracker.gfw import GFWClient, GFWError, bbox_to_polygon

BOX = {"min_lat": 24.5, "max_lat": 27.0, "min_lon": 55.5, "max_lon": 58.5}


def _client(handler):
    return GFWClient(token="test-token", transport=httpx.MockTransport(handler))


def test_bbox_to_polygon_is_closed_lon_lat():
    ring = bbox_to_polygon(BOX)["coordinates"][0]
    assert ring[0] == ring[-1] == [55.5, 24.5]
    assert ring[2] == [58.5, 27.0]


async def test_search_vessels_flattens_self_reported_info():
    async def handler(req: httpx.Request):
        assert req.headers["authorization"] == "Bearer test-token"
        assert req.url.params["query"] == "352001234"
        assert req.url.params["datasets[0]"] == "public-global-vessel-identity:latest"
        return httpx.Response(
            200,
            json={
                "entries": [
                    {
                        "selfReportedInfo": [
                            {
                                "id": "abc-1",
                                "ssvid": "352001234",
                                "imo": "9000001",
                                "shipname": "DARK STAR",
                                "flag": "PAN",
                            }
                        ]
                    }
                ]
            },
        )

    async with _client(handler) as c:
        hits = await c.search_vessels("352001234")
        ids = await c.vessel_ids_for_mmsi(352001234)
    assert hits == [
        {
            "id": "abc-1",
            "mmsi": 352001234,
            "imo": 9000001,
            "name": "DARK STAR",
            "flag": "PAN",
            "first_seen": None,
            "last_seen": None,
        }
    ]
    assert ids == ["abc-1"]


async def test_events_paginates_and_sends_polygon():
    seen: list[dict] = []

    async def handler(req: httpx.Request):
        body = json.loads(req.content)
        seen.append({"offset": int(req.url.params["offset"]), "body": body})
        if int(req.url.params["offset"]) == 0:
            return httpx.Response(200, json={"entries": [{"id": "e1"}], "nextOffset": 1})
        return httpx.Response(200, json={"entries": [{"id": "e2"}], "nextOffset": None})

    async with _client(handler) as c:
        ev = await c.events(
            ["encounter", "loitering"], date(2026, 8, 1), date(2026, 9, 1), bbox=BOX
        )
    assert [e["id"] for e in ev] == ["e1", "e2"]
    assert [s["offset"] for s in seen] == [0, 1]
    b = seen[0]["body"]
    assert b["datasets"] == [
        "public-global-encounters-events:latest",
        "public-global-loitering-events:latest",
    ]
    assert b["startDate"] == "2026-08-01" and b["endDate"] == "2026-09-01"
    assert b["geometry"]["type"] == "Polygon"


async def test_sar_unmatched_filter_and_parse():
    async def handler(req: httpx.Request):
        assert req.url.params["filters[0]"] == "matched='false'"
        assert req.url.params["datasets[0]"] == "public-global-sar-presence:latest"
        assert "group-by" not in req.url.params
        return httpx.Response(
            200,
            json={
                "entries": [
                    {
                        "public-global-sar-presence:v4.0": [
                            {"date": "2026-09-10 03:00", "detections": 2, "lat": 25.9, "lon": 56.3}
                        ]
                    }
                ]
            },
        )

    async with _client(handler) as c:
        dets = await c.sar_detections(BOX, date(2026, 9, 1), date(2026, 9, 15))
    assert len(dets) == 1
    d = dets[0]
    assert (d.lat, d.lon, d.detections, d.matched, d.mmsi) == (25.9, 56.3, 2, False, None)


async def test_error_status_raises():
    async def handler(req: httpx.Request):
        return httpx.Response(403, json={"detail": "Insufficient permissions"})

    async with _client(handler) as c:
        with pytest.raises(GFWError, match="403"):
            await c.search_vessels("foo")


def test_missing_token_raises(monkeypatch):
    import dataclasses

    from ship_tracker import gfw

    monkeypatch.setattr(gfw, "settings", dataclasses.replace(gfw.settings, gfw_api_token=None))
    with pytest.raises(GFWError, match="GFW_API_TOKEN"):
        GFWClient()


async def test_event_pagination_cap_is_failure_not_partial_success():
    async def handler(req):
        return httpx.Response(200, json={"entries": [{"id": "x"}], "nextOffset": 1, "total": 2})

    async with _client(handler) as c:
        with pytest.raises(GFWError, match="page limit"):
            await c.events(["GAP"], date(2026, 8, 1), date(2026, 9, 1), bbox=BOX, max_pages=1)


async def test_sar_flat_response_is_supported_without_invented_scene_time():
    async def handler(req):
        return httpx.Response(
            200, json={"entries": [{"date": "2026-09-01", "lat": 25, "lon": 56, "detections": 3}]}
        )

    async with _client(handler) as c:
        rows = await c.sar_detections(BOX, date(2026, 9, 1), date(2026, 9, 2))
    assert rows[0].date == "2026-09-01"
    assert rows[0].precision == "grid_cell_summary"
    assert rows[0].raw["record"]["detections"] == 3
