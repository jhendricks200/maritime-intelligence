"""Hand-audit helper: recompute key fact-pack numbers from raw AIS rows.

For a random sample of packs it compares, against ais_positions directly (not the
10-minute bins): the median antenna distance of near-simultaneous fix pairs
(within 3 minutes), each ship's median speed and the fix counts. Read-only.
Usage (from backend/): .venv/bin/python ../scripts/audit_packs.py [n]
"""

import asyncio
import json
import os
import random
import statistics
import sys
from datetime import datetime
from pathlib import Path

import asyncpg

ROOT = Path(__file__).resolve().parents[1]
DB = os.environ.get(
    "DATABASE_URL", "postgresql://shiptracker:shiptracker@localhost:5433/shiptracker"
)


async def main(n: int) -> None:
    packs = sorted((ROOT / "outputs/cases/sep/packs").glob("*/facts.json"))
    random.seed(1208)
    conn = await asyncpg.connect(DB)
    rows_out = []
    for p in random.sample(packs, min(n, len(packs))):
        f = json.loads(p.read_text())
        ev = f["evidence"]
        a, b = ev["ship_A"]["mmsi"], ev["ship_B"]["mmsi"]
        s, e = (
            datetime.fromisoformat(ev["window"]["start"]),
            datetime.fromisoformat(ev["window"]["end"]),
        )
        d = await conn.fetch(
            """SELECT ST_Distance(x.geom, y.geom) AS d FROM ais_positions x
               JOIN LATERAL (SELECT geom FROM ais_positions y WHERE y.mmsi=$2
                 AND y.ts BETWEEN x.ts - interval '3 min' AND x.ts + interval '3 min'
                 ORDER BY abs(extract(epoch FROM y.ts - x.ts)) LIMIT 1) y ON TRUE
               WHERE x.mmsi=$1 AND x.ts BETWEEN $3 AND $4""",
            a,
            b,
            s,
            e,
        )
        sp = {}
        for m in (a, b):
            r = await conn.fetch(
                "SELECT speed FROM ais_positions WHERE mmsi=$1 AND ts BETWEEN $2 AND $3 AND speed < 102",
                m,
                s,
                e,
            )
            sp[m] = statistics.median([x["speed"] for x in r]) if r else None
        dist = [x["d"] for x in d]
        within = sum(x <= 200 for x in dist)
        rows_out.append(
            {
                "case": f["case_id"],
                "pack_median_m": ev["antenna_distance_m"]["median"],
                "raw_median_m": round(statistics.median(dist), 1) if dist else None,
                "raw_pairs": len(dist),
                "raw_pairs_within_200m": within,
                "pack_speed_A": ev["ship_A"]["speed_kn_median_during"],
                "raw_speed_A": sp[a],
                "pack_speed_B": ev["ship_B"]["speed_kn_median_during"],
                "raw_speed_B": sp[b],
                "pack_fixes_A": ev["ship_A"]["fixes_during"],
                "pack_fixes_B": ev["ship_B"]["fixes_during"],
            }
        )
    await conn.close()
    out = ROOT / "outputs/cases/sep/audit.json"
    out.write_text(json.dumps(rows_out, indent=1, default=str))
    for r in rows_out:
        print(r)


asyncio.run(main(int(sys.argv[1]) if len(sys.argv) > 1 else 10))
