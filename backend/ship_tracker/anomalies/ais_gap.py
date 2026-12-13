"""AIS gaps: a vessel stops transmitting while others nearby keep reporting.

Two cases feed the same ``ais_gap`` anomaly type:

* **open** gap: last fix is older than ``GAP_MINUTES`` and the vessel has not
  come back. This is the shadow-fleet case and the one the demo rule missed.
* **closed** gap: the vessel reappeared after ``GAP_MINUTES`` or more.

Both require the last fix to be well inside the box (not an exit) and at
least one *other* vessel to have reported within ``COVERAGE_RADIUS_M`` of it
during the silence, which supplies local coverage context. It cannot establish deliberate
AIS shutdown or coverage along the vessel's unobserved route. Continuing gaps are merged into one row by ``db.upsert_anomaly``.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import asyncpg

from ..config import BOX_EDGE_MARGIN_DEG

GAP_MINUTES = 60
LOOKBACK_HOURS = 24  # how far back a vessel's last fix may be for an open gap
COVERAGE_RADIUS_M = 30_000
MAX_IMPLIED_SPEED_KN = 40.0  # faster than this between fixes -> spoof / duplicate MMSI


def _inner(bbox: dict[str, float]) -> tuple[float, float, float, float]:
    m = BOX_EDGE_MARGIN_DEG
    return (
        bbox["min_lat"] + m,
        bbox["max_lat"] - m,
        bbox["min_lon"] + m,
        bbox["max_lon"] - m,
    )


async def check_ais_gap(
    pool: asyncpg.Pool,
    bbox: dict[str, float],
    since: datetime,
    *,
    gap_minutes: int = GAP_MINUTES,
    tankers_only: bool = False,
    lookback_hours: int = LOOKBACK_HOURS,
) -> list[dict[str, Any]]:
    now = datetime.now(tz=UTC)
    lookback = now - timedelta(hours=lookback_hours)
    min_lat, max_lat, min_lon, max_lon = _inner(bbox)

    # Feed-outage guard: if nothing at all arrived recently, every vessel
    # looks dark and none of it is evidence.
    recent_total = await pool.fetchval(
        "SELECT COUNT(*) FROM ais_positions WHERE ts >= $1 AND ts <= NOW();",
        now - timedelta(minutes=30),
    )
    if not recent_total:
        return []

    results: list[dict[str, Any]] = []

    # --- open gaps ---------------------------------------------------------
    rows = await pool.fetch(
        """
        WITH last_fix AS (
            SELECT DISTINCT ON (mmsi) mmsi, ts, lat, lon, speed, geom
            FROM ais_positions
            WHERE ts >= $1 AND ts <= NOW()
            ORDER BY mmsi, ts DESC
        )
        SELECT l.mmsi, l.ts, l.lat, l.lon, l.speed,
               (SELECT COUNT(DISTINCT o.mmsi) FROM ais_positions o
                 WHERE o.ts >= NOW() - INTERVAL '30 minutes' AND o.ts <= NOW()
                   AND o.mmsi <> l.mmsi
                   AND ST_DWithin(o.geom, l.geom, $7)) AS neighbours_since
        FROM last_fix l
        WHERE l.ts < $2
          AND l.lat BETWEEN $3 AND $4
          AND l.lon BETWEEN $5 AND $6
          AND (NOT $8::boolean OR EXISTS (SELECT 1 FROM vessels v WHERE v.mmsi=l.mmsi AND v.ship_type='tanker'));
        """,
        lookback,
        now - timedelta(minutes=gap_minutes),
        min_lat,
        max_lat,
        min_lon,
        max_lon,
        float(COVERAGE_RADIUS_M),
        tankers_only,
    )
    for r in rows:
        if not r["neighbours_since"]:
            continue  # nobody else heard from there either: insufficient local coverage evidence
        gap_min = (now - r["ts"]).total_seconds() / 60.0
        results.append(
            {
                "mmsi": r["mmsi"],
                "type": "ais_gap",
                "severity": "high" if gap_min > 180 else "medium",
                "start_ts": r["ts"],
                "end_ts": None,
                "lat": r["lat"],
                "lon": r["lon"],
                "details": {
                    "open": True,
                    "interpretation": "Observed AIS absence; cause undetermined",
                    "gap_minutes": round(gap_min),
                    "threshold_minutes": gap_minutes,
                    "last_speed_knots": r["speed"],
                    "neighbours_reporting": int(r["neighbours_since"]),
                },
            }
        )

    # --- closed gaps (reappearance inside the window) ----------------------
    rows = await pool.fetch(
        """
        WITH ordered AS (
            SELECT mmsi, ts, lat, lon, geom,
                   LAG(ts) OVER (PARTITION BY mmsi ORDER BY ts) AS prev_ts,
                   LAG(lat) OVER (PARTITION BY mmsi ORDER BY ts) AS prev_lat,
                   LAG(lon) OVER (PARTITION BY mmsi ORDER BY ts) AS prev_lon,
                   LAG(geom) OVER (PARTITION BY mmsi ORDER BY ts) AS prev_geom
            FROM ais_positions
            WHERE ts >= $1 AND ts <= NOW()
        )
        SELECT o.mmsi, o.prev_ts AS gap_start, o.ts AS gap_end,
               o.prev_lat, o.prev_lon, o.lat, o.lon,
               ST_Distance(o.prev_geom, o.geom) AS moved_m,
               extract(epoch FROM (o.ts - o.prev_ts)) / 60.0 AS gap_minutes,
               (SELECT COUNT(DISTINCT x.mmsi) FROM ais_positions x
                 WHERE x.ts > o.prev_ts AND x.ts < o.ts AND x.mmsi <> o.mmsi
                   AND ST_DWithin(x.geom, o.prev_geom, $8)) AS neighbours_during
        FROM ordered o
        WHERE o.prev_ts IS NOT NULL
          AND o.ts >= $2
          AND (o.ts - o.prev_ts) > make_interval(mins => $3)
          AND o.prev_lat BETWEEN $4 AND $5 AND o.prev_lon BETWEEN $6 AND $7
          AND o.lat BETWEEN $4 AND $5 AND o.lon BETWEEN $6 AND $7
          AND (NOT $9::boolean OR EXISTS (SELECT 1 FROM vessels v WHERE v.mmsi=o.mmsi AND v.ship_type='tanker'));
        """,
        lookback,
        since,
        gap_minutes,
        min_lat,
        max_lat,
        min_lon,
        max_lon,
        float(COVERAGE_RADIUS_M),
        tankers_only,
    )
    for r in rows:
        if not r["neighbours_during"]:
            continue
        gap_min = float(r["gap_minutes"])
        implied_kn = (float(r["moved_m"]) / 1852.0) / (gap_min / 60.0)
        results.append(
            {
                "mmsi": r["mmsi"],
                "type": "ais_gap",
                "severity": "high" if gap_min > 180 else "medium",
                "start_ts": r["gap_start"],
                "end_ts": r["gap_end"],
                "lat": r["prev_lat"],
                "lon": r["prev_lon"],
                "details": {
                    "open": False,
                    "interpretation": "Observed AIS absence; cause undetermined",
                    "gap_minutes": round(gap_min),
                    "threshold_minutes": gap_minutes,
                    "reappeared_lat": r["lat"],
                    "reappeared_lon": r["lon"],
                    "moved_km": round(float(r["moved_m"]) / 1000.0, 1),
                    "implied_speed_knots": round(implied_kn, 1),
                    "implausible_track": implied_kn > MAX_IMPLIED_SPEED_KN,
                    "neighbours_reporting": int(r["neighbours_during"]),
                },
            }
        )
    return results
