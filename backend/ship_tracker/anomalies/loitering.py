"""Loitering: a tanker or cargo ship near-stationary for 2+ hours outside any anchorage."""

from __future__ import annotations

from datetime import datetime
from typing import Any

import asyncpg

from ._common import IN_EXCLUSION_ZONE

LOITER_SPEED_KNOTS = 1.0
LOITER_MIN_HOURS = 2
LOITER_MAX_DRIFT_M = 1500  # a ship drifting further than this is underway, not loitering


async def check_loitering(
    pool: asyncpg.Pool,
    bbox: dict[str, float],
    since: datetime,
    *,
    min_hours: int = LOITER_MIN_HOURS,
    tankers_only: bool = False,
) -> list[dict[str, Any]]:
    """Return loitering anomalies.

    Filters that the demo version lacked: anchorages are excluded, service
    craft are excluded, the ship must not have drifted more than
    ``LOITER_MAX_DRIFT_M`` (so a slow transit does not count), and the
    result carries the AIS navigational status so a reader can see whether
    the crew declared "at anchor" or "underway" while sitting still.
    """
    rows = await pool.fetch(
        f"""
        WITH observations AS (
            SELECT p.*, v.ship_type,
                (p.speed >= 0 AND p.speed < $6
                 AND p.lat BETWEEN $2 AND $3 AND p.lon BETWEEN $4 AND $5
                 AND NOT {IN_EXCLUSION_ZONE.format(geom="p.geom")}) AS eligible,
                LAG(p.ts) OVER (PARTITION BY p.mmsi ORDER BY p.ts) AS prev_ts
            FROM ais_positions p JOIN vessels v ON v.mmsi = p.mmsi
            WHERE p.ts >= $1 AND p.ts <= NOW()
              AND v.ship_type = ANY($8::text[])
        ), segmented AS (
            SELECT *, SUM(CASE WHEN eligible IS NOT TRUE
                          OR ts - prev_ts > INTERVAL '15 minutes' THEN 1 ELSE 0 END)
                          OVER (PARTITION BY mmsi ORDER BY ts) AS segment
            FROM observations
        ), latest AS (
            SELECT DISTINCT ON (mmsi) mmsi, segment, eligible, ts
            FROM segmented ORDER BY mmsi, ts DESC
        )
        SELECT p.mmsi, AVG(p.speed) AS avg_speed, COUNT(*) AS pos_count,
            MIN(p.ts) AS start_ts, MAX(p.ts) AS end_ts,
            AVG(p.lat) AS centroid_lat, AVG(p.lon) AS centroid_lon,
            ST_Distance(
                ST_SetSRID(ST_MakePoint(MIN(p.lon), MIN(p.lat)), 4326)::geography,
                ST_SetSRID(ST_MakePoint(MAX(p.lon), MAX(p.lat)), 4326)::geography
            ) AS drift_m,
            MODE() WITHIN GROUP (ORDER BY p.nav_status) AS nav_status,
            MAX(p.ship_type) AS ship_type
        FROM segmented p JOIN latest l USING (mmsi, segment)
        WHERE p.eligible AND l.eligible AND l.ts >= NOW() - INTERVAL '15 minutes'
        GROUP BY p.mmsi
        HAVING COUNT(*) >= 3
          AND MAX(p.ts) - MIN(p.ts) > make_interval(hours => $7);
        """,
        since,
        bbox["min_lat"],
        bbox["max_lat"],
        bbox["min_lon"],
        bbox["max_lon"],
        LOITER_SPEED_KNOTS,
        min_hours,
        ["tanker"] if tankers_only else ["tanker", "cargo"],
    )

    results: list[dict[str, Any]] = []
    for r in rows:
        drift_m = float(r["drift_m"] or 0.0)
        if drift_m > LOITER_MAX_DRIFT_M:
            continue
        results.append(
            {
                "mmsi": r["mmsi"],
                "type": "loitering",
                "severity": "high" if r["ship_type"] == "tanker" else "medium",
                "start_ts": r["start_ts"],
                "end_ts": r["end_ts"],
                "lat": float(r["centroid_lat"]),
                "lon": float(r["centroid_lon"]),
                "details": {
                    "threshold_hours": min_hours,
                    "avg_speed_knots": round(float(r["avg_speed"]), 2),
                    "position_count": int(r["pos_count"]),
                    "drift_m": round(drift_m),
                    "nav_status": r["nav_status"],
                    "ship_type": r["ship_type"],
                },
            }
        )
    return results
