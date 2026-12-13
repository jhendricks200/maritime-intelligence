"""IMO-level returns after >72 hours without an observed AIS position.

No local-coverage inference or area constraint: report where the return is,
including outside every configured area. First-ever observations cannot prove a gap.
"""

from datetime import datetime

from ..config import BOXES, WATCHLIST


async def check_reappearance(pool, since: datetime):
    rows = await pool.fetch(
        """
        SELECT p.imo,p.mmsi,p.ts,p.lat,p.lon,prev.ts AS previous_ts,prev.mmsi AS previous_mmsi
        FROM ais_positions p
        JOIN LATERAL (
            SELECT q.ts,q.mmsi FROM ais_positions q
            WHERE q.imo=p.imo AND q.ts<p.ts ORDER BY q.ts DESC LIMIT 1
        ) prev ON TRUE
        WHERE p.imo = ANY($1::bigint[]) AND p.ts >= $2 AND p.ts <= NOW()
          AND p.ts-prev.ts > INTERVAL '72 hours'
        ORDER BY p.ts
    """,
        [v.imo for v in WATCHLIST.vessels],
        since,
    )
    results = []
    for r in rows:
        boxes = [
            name
            for name, b in BOXES.items()
            if b["min_lat"] <= r["lat"] <= b["max_lat"] and b["min_lon"] <= r["lon"] <= b["max_lon"]
        ]
        results.append(
            dict(
                mmsi=r["mmsi"],
                type="watchlist_reappearance",
                severity="high",
                start_ts=r["previous_ts"],
                end_ts=r["ts"],
                lat=r["lat"],
                lon=r["lon"],
                external_id=f"reappearance:{r['imo']}:{r['previous_ts'].isoformat()}:{r['ts'].isoformat()}",
                details=dict(
                    imo=r["imo"],
                    previous_mmsi=r["previous_mmsi"],
                    current_mmsi=r["mmsi"],
                    gap_hours=(r["ts"] - r["previous_ts"]).total_seconds() / 3600,
                    boxes=boxes,
                    outside_configured_boxes=not boxes,
                    interpretation="Return after a gap in locally observed AIS positions; shutdown not established",
                    cohorts=[v.cohort for v in WATCHLIST.matches(r["imo"])],
                ),
            )
        )
    return results
