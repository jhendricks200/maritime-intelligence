"""Ship-to-ship proximity: two non-service vessels alongside, slow, for 30+ minutes."""

from __future__ import annotations

from datetime import datetime
from typing import Any

import asyncpg

from ._common import IN_EXCLUSION_ZONE

STS_DISTANCE_M = 500
STS_MAX_SPEED = 3.0
STS_MAX_TS_SKEW_MIN = 10  # both fixes must be from roughly the same moment
STS_MIN_DURATION_MIN = 30  # pair must have been close this long to fire


async def check_sts_proximity(
    pool: asyncpg.Pool,
    bbox: dict[str, float],
    since: datetime,
    *,
    distance_m: float = STS_DISTANCE_M,
    min_duration_min: int = STS_MIN_DURATION_MIN,
    tankers_only: bool = False,
    exclude_zones: bool = True,
) -> list[dict[str, Any]]:
    """Return STS anomalies, one per vessel in each qualifying pair.

    Compared with the demo rule this uses each vessel's *latest* fix (not its
    latest slow fix), requires the two fixes to be within
    ``STS_MAX_TS_SKEW_MIN`` of each other, ignores tugs / pilot boats /
    fishing / passenger craft and anchorages, and requires the pair to have
    been within range for at least ``STS_MIN_DURATION_MIN`` inside the window.
    """
    rows = await pool.fetch(
        f"""
        WITH latest AS (
            SELECT DISTINCT ON (p.mmsi) p.*, v.ship_type
            FROM ais_positions p
            JOIN vessels v ON v.mmsi = p.mmsi
            WHERE p.ts >= $1 AND p.ts <= NOW()
              AND v.ship_type = ANY($9::text[])
            ORDER BY p.mmsi, p.ts DESC
        ), slow AS (
            SELECT l.* FROM latest l
            WHERE l.ts >= NOW() - INTERVAL '10 minutes'
              AND l.lat BETWEEN $2 AND $3 AND l.lon BETWEEN $4 AND $5
              AND l.speed >= 0 AND l.speed < $6
              AND (NOT $10::boolean OR NOT {IN_EXCLUSION_ZONE.format(geom="l.geom")})
        ), pairs AS (
            SELECT a.mmsi AS mmsi_a, b.mmsi AS mmsi_b,
                   a.speed AS speed_a, b.speed AS speed_b,
                   a.ship_type AS type_a, b.ship_type AS type_b,
                   LEAST(a.ts, b.ts) AS pair_ts,
                   ST_Distance(a.geom, b.geom) AS dist_m,
                   (a.lat + b.lat) / 2.0 AS mid_lat,
                   (a.lon + b.lon) / 2.0 AS mid_lon
            FROM slow a JOIN slow b ON b.mmsi > a.mmsi
            WHERE ST_DWithin(a.geom, b.geom, $7)
              AND abs(extract(epoch FROM (a.ts - b.ts))) <= $8 * 60
        )
        SELECT pr.*, t.ts AS sample_ts, y.ts AS partner_ts,
               COALESCE(x.speed >= 0 AND x.speed < $6
                 AND y.speed >= 0 AND y.speed < $6
                 AND ST_DWithin(x.geom, y.geom, $7)
                 AND x.lat BETWEEN $2 AND $3 AND x.lon BETWEEN $4 AND $5
                 AND y.lat BETWEEN $2 AND $3 AND y.lon BETWEEN $4 AND $5
                 AND (NOT $10::boolean OR NOT {IN_EXCLUSION_ZONE.format(geom="x.geom")})
                 AND (NOT $10::boolean OR NOT {IN_EXCLUSION_ZONE.format(geom="y.geom")}), FALSE) AS close
        FROM pairs pr
        JOIN LATERAL (
            SELECT DISTINCT p.ts FROM ais_positions p
            WHERE p.mmsi IN (pr.mmsi_a, pr.mmsi_b)
              AND p.ts >= $1 AND p.ts <= pr.pair_ts
        ) t ON TRUE
        LEFT JOIN LATERAL (
            SELECT p.* FROM ais_positions p
            WHERE p.mmsi = pr.mmsi_a
              AND p.ts >= $1 AND p.ts <= pr.pair_ts
              AND p.ts BETWEEN t.ts - make_interval(mins => $8)
                           AND t.ts + make_interval(mins => $8)
            ORDER BY abs(extract(epoch FROM (p.ts - t.ts))), p.ts DESC LIMIT 1
        ) x ON TRUE
        LEFT JOIN LATERAL (
            SELECT p.* FROM ais_positions p
            WHERE p.mmsi = pr.mmsi_b
              AND p.ts >= $1 AND p.ts <= pr.pair_ts
              AND p.ts BETWEEN t.ts - make_interval(mins => $8)
                           AND t.ts + make_interval(mins => $8)
            ORDER BY abs(extract(epoch FROM (p.ts - t.ts))), p.ts DESC LIMIT 1
        ) y ON TRUE
        ORDER BY pr.mmsi_a, pr.mmsi_b, t.ts;
        """,
        since,
        bbox["min_lat"],
        bbox["max_lat"],
        bbox["min_lon"],
        bbox["max_lon"],
        STS_MAX_SPEED,
        float(distance_m),
        STS_MAX_TS_SKEW_MIN,
        ["tanker"] if tankers_only else ["tanker", "cargo"],
        exclude_zones,
    )

    from itertools import groupby

    results: list[dict[str, Any]] = []
    for _, group in groupby(rows, key=lambda r: (r["mmsi_a"], r["mmsi_b"])):
        samples = list(group)
        r = samples[-1]
        close_since = _continuous_start(samples)
        if close_since is None:
            continue
        duration_min = (r["pair_ts"] - close_since).total_seconds() / 60.0
        if duration_min <= min_duration_min:
            continue
        both_tankers = r["type_a"] == "tanker" and r["type_b"] == "tanker"
        details = {
            "threshold_distance_m": distance_m,
            "threshold_duration_min": min_duration_min,
            "interpretation": "Sustained tanker proximity; transfer not established",
            "distance_m": round(float(r["dist_m"]), 1),
            "duration_min": round(duration_min),
            "speed_a_knots": round(float(r["speed_a"]), 2),
            "speed_b_knots": round(float(r["speed_b"]), 2),
            "type_a": r["type_a"],
            "type_b": r["type_b"],
        }
        for mmsi, partner in ((r["mmsi_a"], r["mmsi_b"]), (r["mmsi_b"], r["mmsi_a"])):
            results.append(
                {
                    "mmsi": mmsi,
                    "type": "sts_proximity",
                    "severity": "high" if both_tankers else "medium",
                    "start_ts": close_since,
                    "end_ts": r["pair_ts"],
                    "lat": float(r["mid_lat"]),
                    "lon": float(r["mid_lon"]),
                    "details": {**details, "partner_mmsi": int(partner)},
                }
            )
    return results


def _continuous_start(samples: list[dict[str, Any]]) -> datetime | None:
    """Require repeated contemporaneous fixes, with no observed break or long silence."""
    start = previous = partner_previous = None
    max_gap = STS_MAX_TS_SKEW_MIN * 60
    for sample in samples:
        ts, partner = sample["sample_ts"], sample["partner_ts"]
        if not sample["close"] or partner is None:
            start = previous = partner_previous = None
            continue
        if (
            previous is None
            or (ts - previous).total_seconds() > max_gap
            or abs((partner - partner_previous).total_seconds()) > max_gap
        ):
            start = max(ts, partner)
        previous, partner_previous = ts, partner
    if previous is None or (samples[-1]["pair_ts"] - previous).total_seconds() > max_gap:
        return None
    return start
