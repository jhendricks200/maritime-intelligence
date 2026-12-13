"""Undeclared destination: a tanker or cargo ship underway with no real destination set.

Low-value on its own (many honest crews never fill the field) so severity is
``low`` and it is meant as corroboration next to a gap or STS hit, not as a
trigger. A proper declared-port-versus-heading check needs a port table and
is deferred.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

import asyncpg

# Destinations treated as "not declared" (upper-cased, stripped).
VOID_DESTINATIONS = {
    "",
    "VOID",
    "NONAME",
    "N/A",
    "NA",
    "NONE",
    "0",
    "NIL",
    "NULL",
    "UNKNOWN",
    "FOR ORDERS",
    "FOR ORDER",
    "F/O",
    "TBA",
    "TBN",
    "TBC",
    "AT SEA",
    "SEA",
    "DRIFTING",
    "ANCHORAGE",
    "OPL",
    "ORDERS",
    "AWAITING ORDERS",
    "WAITING",
    "-",
    "--",
    "---",
    "...",
    "?",
    "??",
    "???",
}

MOVING_SPEED_THRESHOLD = 5.0


async def check_destination_mismatch(
    pool: asyncpg.Pool,
    bbox: dict[str, float],
    since: datetime,
) -> list[dict[str, Any]]:
    rows = await pool.fetch(
        """
        WITH latest AS (SELECT DISTINCT ON (mmsi) * FROM ais_positions
            WHERE ts >= $1 AND ts <= NOW() ORDER BY mmsi, ts DESC)
        SELECT
            p.mmsi, p.ts, p.lat, p.lon, p.speed, p.course,
            v.destination, v.name, v.ship_type
        FROM latest p
        JOIN vessels v ON v.mmsi = p.mmsi
        WHERE p.ts >= NOW() - INTERVAL '15 minutes'
          AND p.lat BETWEEN $2 AND $3
          AND p.lon BETWEEN $4 AND $5
          AND v.destination IS NOT NULL
          AND v.ship_type IN ('tanker', 'cargo')
          AND p.speed IS NOT NULL AND p.speed > $6
        ORDER BY p.mmsi, p.ts DESC;
        """,
        since,
        bbox["min_lat"],
        bbox["max_lat"],
        bbox["min_lon"],
        bbox["max_lon"],
        MOVING_SPEED_THRESHOLD,
    )
    results: list[dict[str, Any]] = []
    for r in rows:
        dest = " ".join((r["destination"] or "").strip().upper().split())
        if dest not in VOID_DESTINATIONS:
            continue
        results.append(
            {
                "mmsi": r["mmsi"],
                "type": "destination_mismatch",
                "severity": "low",
                "start_ts": r["ts"],
                "end_ts": r["ts"],
                "lat": r["lat"],
                "lon": r["lon"],
                "details": {
                    "declared_destination": r["destination"],
                    "speed_knots": round(float(r["speed"]), 2),
                    "course": r["course"],
                    "ship_type": r["ship_type"],
                },
            }
        )
    return results
