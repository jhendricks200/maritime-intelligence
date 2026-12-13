"""Global Fishing Watch (GFW) API v3 client.

Three calls matter for the evidence pipeline:

* ``search_vessels``   MMSI / IMO / name  ->  GFW vessel ids (needed by the events API)
* ``events``           encounters (STS), loitering, AIS gaps, port visits, by box or vessel
* ``sar_detections``   Sentinel-1 ship detections; ``matched=False`` means no AIS under the hull

Token: free for non-commercial use, ``GFW_API_TOKEN`` in ``backend/.env``.
Published output must carry "Powered by Global Fishing Watch".

Run ``python -m ship_tracker.gfw --help`` for a manual check CLI.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx

from .config import BOXES, settings

logger = logging.getLogger(__name__)

BASE_URL = "https://gateway.api.globalfishingwatch.org/v3"

EVENT_DATASETS: dict[str, str] = {
    "ENCOUNTER": "public-global-encounters-events:latest",
    "LOITERING": "public-global-loitering-events:latest",
    "GAP": "public-global-gaps-events:latest",
    "PORT_VISIT": "public-global-port-visits-events:latest",
    "FISHING": "public-global-fishing-events:latest",
}
VESSEL_DATASET = "public-global-vessel-identity:latest"
SAR_DATASET = "public-global-sar-presence:latest"

BBox = dict[str, float]  # min_lat / max_lat / min_lon / max_lon


class GFWError(RuntimeError):
    """Raised for non-2xx responses, with the API's error body attached."""


def bbox_to_polygon(bbox: BBox) -> dict[str, Any]:
    """GeoJSON Polygon (lon, lat order, closed ring) for a bbox dict."""
    w, s, e, n = bbox["min_lon"], bbox["min_lat"], bbox["max_lon"], bbox["max_lat"]
    return {"type": "Polygon", "coordinates": [[[w, s], [e, s], [e, n], [w, n], [w, s]]]}


def _iso_date(d: date | datetime) -> str:
    return d.strftime("%Y-%m-%d")


@dataclass
class SarDetection:
    lat: float
    lon: float
    date: str
    detections: int
    matched: bool
    mmsi: int | None = None
    ship_name: str | None = None
    flag: str | None = None
    vessel_id: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)
    spatial_resolution_degrees: float = 0.01
    temporal_resolution: str = "HOURLY"
    precision: str = "grid_cell_summary"


class GFWClient:
    """Thin async wrapper. Pass ``transport`` in tests to avoid the network."""

    def __init__(
        self,
        token: str | None = None,
        *,
        base_url: str = BASE_URL,
        timeout: float = 120.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.rate_headers: dict[str, str] = {}
        self.responses: list[dict[str, Any]] = []
        self.token = token or settings.gfw_api_token
        if not self.token:
            raise GFWError("GFW_API_TOKEN is not set (see backend/.env.example)")
        self._client = httpx.AsyncClient(
            base_url=base_url,
            headers={"Authorization": f"Bearer {self.token}"},
            timeout=timeout,
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def __aenter__(self) -> GFWClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def _request(self, method: str, path: str, **kw: Any) -> dict[str, Any]:
        resp = await self._client.request(method, path, **kw)
        self.rate_headers = {k: v for k, v in resp.headers.items() if k.startswith("x-ratelimit-")}
        if resp.status_code >= 400:
            raise GFWError(f"{method} {path} -> {resp.status_code}: {resp.text[:500]}")
        data = resp.json()
        self.responses.append(
            {
                "method": method,
                "path": path,
                "query": kw.get("params"),
                "body": kw.get("json"),
                "response": data,
            }
        )
        return data

    # -- vessels ------------------------------------------------------------

    async def search_vessels(self, query: str, *, limit: int = 10) -> list[dict[str, Any]]:
        """Free-text search (MMSI, IMO, callsign or name; min 3 chars).

        Returns a flat list of ``{"id", "mmsi", "imo", "name", "flag"}`` drawn
        from each entry's ``selfReportedInfo`` (``id`` is the GFW vessel id
        that the events API expects).
        """
        params: list[tuple[str, str]] = [
            ("query", query),
            ("datasets[0]", VESSEL_DATASET),
            ("limit", str(limit)),
        ]
        data = await self._request("GET", "/vessels/search", params=params)
        if data.get("total", 0) > len(data.get("entries", [])):
            raise GFWError("Vessel search truncated; refine query before using identities")
        out: list[dict[str, Any]] = []
        for entry in data.get("entries", []):
            for sri in entry.get("selfReportedInfo", []) or []:
                out.append(
                    {
                        "id": sri.get("id"),
                        "mmsi": _to_int(sri.get("ssvid")),
                        "imo": _to_int(sri.get("imo")),
                        "name": sri.get("shipname"),
                        "flag": sri.get("flag"),
                        "first_seen": sri.get("transmissionDateFrom"),
                        "last_seen": sri.get("transmissionDateTo"),
                    }
                )
        return out

    async def vessel_ids_for_mmsi(self, mmsi: int) -> list[str]:
        hits = await self.search_vessels(str(mmsi))
        return [h["id"] for h in hits if h["mmsi"] == mmsi and h["id"]]

    # -- events -------------------------------------------------------------

    async def events(
        self,
        types: list[str],
        start: date | datetime,
        end: date | datetime,
        *,
        bbox: BBox | None = None,
        vessel_ids: list[str] | None = None,
        min_duration_minutes: int | None = None,
        page_size: int = 500,
        max_pages: int = 20,
    ) -> list[dict[str, Any]]:
        """Fetch events of the given types, paginating until exhausted.

        ``start`` inclusive, ``end`` exclusive (GFW convention). At least one
        of ``bbox`` / ``vessel_ids`` should be given or the query is global.
        """
        datasets = [EVENT_DATASETS[t.upper()] for t in types]
        body: dict[str, Any] = {
            "datasets": datasets,
            "startDate": _iso_date(start),
            "endDate": _iso_date(end),
        }
        if bbox:
            body["geometry"] = bbox_to_polygon(bbox)
        if vessel_ids:
            body["vessels"] = vessel_ids
        if min_duration_minutes:
            body["duration"] = min_duration_minutes

        entries: list[dict[str, Any]] = []
        offset = 0
        for _ in range(max_pages):
            data = await self._request(
                "POST", "/events", params={"offset": offset, "limit": page_size}, json=body
            )
            page = data.get("entries")
            if not isinstance(page, list):
                raise GFWError("Event response missing entries list")
            entries.extend(page)
            nxt = data.get("nextOffset")
            total = data.get("total")
            if total is not None and offset + len(page) >= int(total):
                return entries
            if nxt is None:
                if total is not None and offset + len(page) < int(total):
                    raise GFWError("Event pagination stopped before total was reached")
                return entries
            if not page or int(nxt) <= offset:
                raise GFWError("Event pagination made no progress")
            offset = int(nxt)
        raise GFWError("Event page limit reached; refusing to return partial results")

    # -- SAR detections -----------------------------------------------------

    async def sar_detections(
        self,
        bbox: BBox,
        start: date | datetime,
        end: date | datetime,
        *,
        matched: bool | None = False,
    ) -> list[SarDetection]:
        """Sentinel-1 ship detections inside ``bbox``.

        ``matched=False`` (default) returns only detections GFW could not
        match to AIS. These are grid-cell counts, not individual hull coordinates. ``None`` returns both.
        Note the dataset lags real time by roughly five days.
        """
        params: list[tuple[str, str]] = [
            ("datasets[0]", SAR_DATASET),
            ("format", "JSON"),
            ("spatial-resolution", "HIGH"),
            ("temporal-resolution", "HOURLY"),
            ("spatial-aggregation", "false"),
            ("date-range", f"{_iso_date(start)},{_iso_date(end)}"),
        ]
        if matched is not None:
            params.append(("filters[0]", f"matched='{'true' if matched else 'false'}'"))
        if matched is not False:
            params.append(("group-by", "MMSI"))
        body = {
            "geojson": {
                "type": "FeatureCollection",
                "features": [
                    {"type": "Feature", "properties": {}, "geometry": bbox_to_polygon(bbox)}
                ],
            }
        }
        data = await self._request("POST", "/4wings/report", params=params, json=body)
        out: list[SarDetection] = []
        entries = data.get("entries")
        if not isinstance(entries, list):
            raise GFWError("SAR response missing entries list")
        for entry in entries:
            groups = {SAR_DATASET: [entry]} if "lat" in entry else entry
            for _dataset, rows in groups.items():
                for r in rows or []:
                    is_matched = bool(r.get("mmsi") or r.get("vesselId"))
                    out.append(
                        SarDetection(
                            lat=float(r["lat"]),
                            lon=float(r["lon"]),
                            date=str(r.get("date")),
                            detections=int(r.get("detections", 1)),
                            matched=is_matched if matched is None else bool(matched),
                            mmsi=_to_int(r.get("mmsi")),
                            ship_name=r.get("shipName"),
                            flag=r.get("flag"),
                            vessel_id=r.get("vesselId"),
                            raw={"dataset": _dataset, "record": r},
                        )
                    )
        return out


def _to_int(v: Any) -> int | None:
    try:
        return int(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


# -- CLI ---------------------------------------------------------------------


def _parse_box(s: str) -> BBox:
    if s in BOXES:
        return BOXES[s]
    try:
        min_lat, min_lon, max_lat, max_lon = (float(x) for x in s.split(","))
    except ValueError as e:
        raise argparse.ArgumentTypeError(
            f"box must be a name ({', '.join(BOXES)}) or min_lat,min_lon,max_lat,max_lon"
        ) from e
    return {"min_lat": min_lat, "min_lon": min_lon, "max_lat": max_lat, "max_lon": max_lon}


async def _main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="python -m ship_tracker.gfw")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("vessel", help="look up GFW vessel ids by MMSI / IMO / name")
    p.add_argument("query")

    p = sub.add_parser("events", help="fetch events for a box and/or vessel ids")
    p.add_argument("--type", action="append", required=True, choices=sorted(EVENT_DATASETS))
    p.add_argument("--box", type=_parse_box)
    p.add_argument("--vessel", action="append", help="GFW vessel id (repeatable)")
    p.add_argument("--days", type=int, default=30)

    p = sub.add_parser("sar", help="fetch Sentinel-1 detections for a box")
    p.add_argument("--box", type=_parse_box, required=True)
    p.add_argument("--days", type=int, default=14)
    g = p.add_mutually_exclusive_group()
    g.add_argument("--unmatched", action="store_true", help="dark vessels only (default)")
    g.add_argument("--matched", action="store_true")
    g.add_argument("--all", action="store_true")

    a = ap.parse_args(argv)
    end = datetime.now(tz=UTC).date() + timedelta(days=1)

    async with GFWClient() as c:
        if a.cmd == "vessel":
            out: Any = await c.search_vessels(a.query)
        elif a.cmd == "events":
            if not a.box and not a.vessel:
                ap.error("give --box and/or --vessel")
            out = await c.events(
                a.type, end - timedelta(days=a.days), end, bbox=a.box, vessel_ids=a.vessel
            )
        else:
            matched: bool | None = True if a.matched else None if a.all else False
            dets = await c.sar_detections(a.box, end - timedelta(days=a.days), end, matched=matched)
            out = [d.__dict__ for d in dets]
    json.dump(out, sys.stdout, indent=2, default=str)
    print()
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    sys.exit(asyncio.run(_main(sys.argv[1:])))
