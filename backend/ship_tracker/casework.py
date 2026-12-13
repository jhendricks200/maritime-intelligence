"""Batch case detection for the evaluation, run over a frozen time range.

This is separate from the live anomaly rules in ``anomalies/``: it reads a
database (normally the frozen September copy), changes nothing in it (all work
happens in temp tables inside a transaction that is rolled back) and writes
JSON to an output folder.

Three kinds of event, each counted separately:

* ``encounter`` (observed proximity): two ships, at least one a tanker, whose
  antennas stay within ``ANTENNA_MAX_M`` of each other, slow, for at least
  ``MIN_DURATION_MIN``, with a steady separation (standard deviation under
  ``MAX_DISTANCE_SD_M``). Headings are not used: anchored ships swing.
* ``gap``: a ship stops reporting for ``GAP_MIN_MINUTES`` or more. Every gap is
  kept with the checks that decide whether it counts: the collector was
  running, the ship had been reporting steadily, comparable nearby ships kept
  reporting, and the ship was not last heard near the coverage edge.
* ``last_known_proximity``: during a gap, another ship sat within
  ``ANTENNA_MAX_M`` of the silent ship's last known position.

Antenna allowance: AIS positions are the GPS antenna, not the hull. Two ships
moored side by side can show antenna separations of up to roughly their
lengths' difference plus beams. ``ANTENNA_MAX_M`` (200 m) was chosen after a
hand check: at 300 m, ships anchored as neighbours (steady, but not alongside)
qualified. Both lengths are reported when known. Tugs, passenger craft and
fishing boats are never partners.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import statistics
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import asyncpg

BIN_MIN = 10
ANTENNA_MAX_M = 200.0
MAX_SPEED_KN = 3.0
MIN_DURATION_MIN = 180
MAX_BRIDGE_MIN = 60  # longest stretch with one ship unheard inside an encounter
MAX_DISTANCE_SD_M = 50.0
MIN_BOTH_HEARD_FRAC = 0.5
GAP_MIN_MINUTES = 120
NEIGHBOUR_RADIUS_M = 5_000.0
MIN_COMPARABLE_NEIGHBOURS = 3
MIN_NEIGHBOUR_HOUR_FRAC = 0.9
STEADY_MAX_MEDIAN_INTERVAL_MIN = 10.0
COLLECTOR_MIN_BIN_FRAC = 0.95
LENGTH_TANKER_MIN_M = 140.0
LENGTH_OTHER_MIN_M = 50.0
TANKER = "tanker"
SERVICE_TYPES = {"tug", "passenger", "fishing"}  # never an encounter partner
GFW_BINDING_SINCE = "2026-01-01"


# --------------------------------------------------------------------------
# Pure logic (unit-tested without a database)
# --------------------------------------------------------------------------


@dataclass
class BinObs:
    """One 10-minute bin for a candidate pair. ``dist_m`` is None when either ship was unheard."""

    bin: datetime
    dist_m: float | None
    slow: bool = True


@dataclass
class Episode:
    start: datetime
    end: datetime
    close: list[BinObs] = field(default_factory=list)
    bins_spanned: int = 0

    @property
    def duration_min(self) -> float:
        return (self.end - self.start).total_seconds() / 60.0 + BIN_MIN

    @property
    def both_heard_frac(self) -> float:
        return len(self.close) / self.bins_spanned if self.bins_spanned else 0.0

    @property
    def distance_sd(self) -> float:
        d = [o.dist_m for o in self.close if o.dist_m is not None]
        return statistics.pstdev(d) if len(d) > 1 else 0.0


def split_episodes(
    obs: list[BinObs],
    *,
    max_m: float = ANTENNA_MAX_M,
    max_bridge_min: int = MAX_BRIDGE_MIN,
) -> list[Episode]:
    """Group a pair's bins into episodes.

    A bin where both ships were heard close and slow extends the episode. A bin
    where both were heard but apart (or moving) ends it. Bins where one ship was
    unheard are bridged, but only up to ``max_bridge_min``.
    """
    episodes: list[Episode] = []
    cur: Episode | None = None
    for o in sorted(obs, key=lambda x: x.bin):
        close = o.dist_m is not None and o.dist_m <= max_m and o.slow
        broken = o.dist_m is not None and not close
        if cur is not None and (
            broken or (o.bin - cur.end) > timedelta(minutes=max_bridge_min + BIN_MIN)
        ):
            episodes.append(cur)
            cur = None
        if close:
            if cur is None:
                cur = Episode(start=o.bin, end=o.bin)
            cur.end = o.bin
            cur.close.append(o)
    if cur is not None:
        episodes.append(cur)
    for e in episodes:
        e.bins_spanned = int(e.duration_min // BIN_MIN)
    return episodes


def qualifies(e: Episode) -> bool:
    return (
        e.duration_min >= MIN_DURATION_MIN
        and e.distance_sd < MAX_DISTANCE_SD_M
        and e.both_heard_frac >= MIN_BOTH_HEARD_FRAC
    )


def length_rule(
    type_a: str | None, len_a: float | None, type_b: str | None, len_b: float | None
) -> bool | None:
    """One tanker of at least 140 m and the other ship at least 50 m. None if a length is unknown."""
    if len_a is None or len_b is None:
        return None
    return (type_a == TANKER and len_a >= LENGTH_TANKER_MIN_M and len_b >= LENGTH_OTHER_MIN_M) or (
        type_b == TANKER and len_b >= LENGTH_TANKER_MIN_M and len_a >= LENGTH_OTHER_MIN_M
    )


def gap_counts(checks: dict[str, Any]) -> bool:
    return bool(
        checks["collector_running"]
        and checks["steady_before"]
        and checks["comparable_neighbours_kept_reporting"]
        and not checks["near_coverage_edge"]
    )


# --------------------------------------------------------------------------
# Database work
# --------------------------------------------------------------------------


@dataclass
class Footprint:
    min_lat: float
    max_lat: float
    min_lon: float
    max_lon: float
    edge_lon: float | None = None  # coverage thins east of this longitude

    def near_edge(self, lat: float, lon: float, margin: float = 0.05) -> bool:
        if self.edge_lon is not None and lon >= self.edge_lon:
            return True
        return (
            lat - self.min_lat < margin
            or self.max_lat - lat < margin
            or lon - self.min_lon < margin
            or self.max_lon - lon < margin
        )


async def listed_ships(conn, watchlist_path: Path, gfw_snapshot: Path | None) -> dict[int, dict]:
    """MMSIs of listed ships, by IMO in our vessel records, AIS identity history or GFW history."""
    from .watchlist import load_watchlist

    wl = load_watchlist(watchlist_path)
    by_imo = {v.imo: v.source_name for v in wl.vessels if v.imo}
    out: dict[int, dict] = {}
    for r in await conn.fetch(
        "SELECT mmsi, imo FROM vessels WHERE imo = ANY($1::bigint[])", list(by_imo)
    ):
        out[r["mmsi"]] = {
            "imo": r["imo"],
            "listed_name": by_imo[r["imo"]],
            "matched_by": "vessel_imo",
        }
    has_hist = await conn.fetchval("SELECT to_regclass('ais_identity_observations') IS NOT NULL")
    if has_hist:
        for r in await conn.fetch(
            "SELECT DISTINCT mmsi, imo FROM ais_identity_observations WHERE imo = ANY($1::bigint[])",
            list(by_imo),
        ):
            out.setdefault(
                r["mmsi"],
                {
                    "imo": r["imo"],
                    "listed_name": by_imo[r["imo"]],
                    "matched_by": "ais_identity_history",
                },
            )
    if gfw_snapshot and gfw_snapshot.exists():
        # GFW identity history per listed IMO (a folder of <imo>.json, or one snapshot file).
        files = sorted(gfw_snapshot.glob("*.json")) if gfw_snapshot.is_dir() else [gfw_snapshot]
        records: list[dict] = []
        for f in files:
            data = json.loads(f.read_text())
            items = data if isinstance(data, list) else [data]
            for item in items:
                raw = item.get("raw") if isinstance(item, dict) and "raw" in item else item
                raw = json.loads(raw) if isinstance(raw, str) else raw
                records.extend(raw if isinstance(raw, list) else [raw])
        heard = {r["mmsi"]: r for r in await conn.fetch("SELECT mmsi, imo, name FROM vessels")}
        for ident in records:
            if not isinstance(ident, dict):
                continue
            imo, m = ident.get("imo"), ident.get("mmsi")
            if imo not in by_imo or m not in heard or m in out:
                continue
            ours = heard[m]
            # MMSIs are reused: accept only a binding seen in 2026, with no conflicting
            # IMO on our side and the same broadcast name.
            if (ident.get("last_seen") or "") < GFW_BINDING_SINCE:
                continue
            if ours["imo"] not in (None, imo):
                continue
            if (ours["name"] or "").strip().upper() != (ident.get("name") or "").strip().upper():
                continue
            out[m] = {
                "imo": imo,
                "listed_name": by_imo[imo],
                "matched_by": "gfw_identity_history",
                "gfw_binding": {
                    k: ident.get(k) for k in ("name", "flag", "first_seen", "last_seen")
                },
            }
    return out


async def _prepare(conn, fp: Footprint, start: datetime, end: datetime) -> None:
    await conn.execute(
        f"""
        CREATE TEMP TABLE cw_bins AS
        SELECT mmsi, date_bin('{BIN_MIN} min', ts, timestamptz '2026-01-01') AS bin,
               avg(lat) AS lat, avg(lon) AS lon, avg(NULLIF(speed, 102.3)) AS speed,
               count(*) AS n
        FROM ais_positions
        WHERE ts >= $1 AND ts < $2
          AND lat BETWEEN $3 AND $4 AND lon BETWEEN $5 AND $6
        GROUP BY 1, 2;
        CREATE INDEX ON cw_bins(bin);
        CREATE INDEX ON cw_bins(mmsi, bin);
        CREATE TEMP TABLE cw_running AS
        SELECT date_bin('{BIN_MIN} min', ts, timestamptz '2026-01-01') AS bin, count(*) AS n
        FROM ais_positions WHERE ts >= $1 AND ts < $2 GROUP BY 1;
        """.replace("$1", f"'{start.isoformat()}'::timestamptz")
        .replace("$2", f"'{end.isoformat()}'::timestamptz")
        .replace("$3", str(fp.min_lat))
        .replace("$4", str(fp.max_lat))
        .replace("$5", str(fp.min_lon))
        .replace("$6", str(fp.max_lon))
    )


def _dist_sql(a: str, b: str) -> str:
    return (
        f"ST_Distance(ST_SetSRID(ST_MakePoint({a}.lon,{a}.lat),4326)::geography,"
        f" ST_SetSRID(ST_MakePoint({b}.lon,{b}.lat),4326)::geography)"
    )


async def find_encounters(conn, vessels: dict[int, dict], fp: Footprint) -> list[dict]:
    # Candidate pairs: ever within range in the same bin, one of them a tanker.
    pairs = await conn.fetch(
        f"""
        SELECT DISTINCT LEAST(x.mmsi, y.mmsi) AS a, GREATEST(x.mmsi, y.mmsi) AS b
        FROM cw_bins x JOIN cw_bins y ON x.bin = y.bin AND x.mmsi < y.mmsi
         AND abs(x.lat - y.lat) < 0.005 AND abs(x.lon - y.lon) < 0.005
        WHERE {_dist_sql("x", "y")} <= $1
        """,
        ANTENNA_MAX_M,
    )
    pairs = [
        (p["a"], p["b"])
        for p in pairs
        if TANKER
        in (vessels.get(p["a"], {}).get("ship_type"), vessels.get(p["b"], {}).get("ship_type"))
        and not SERVICE_TYPES
        & {vessels.get(p["a"], {}).get("ship_type"), vessels.get(p["b"], {}).get("ship_type")}
    ]
    if not pairs:
        return []
    rows = await conn.fetch(
        f"""
        WITH p AS (SELECT * FROM unnest($1::bigint[], $2::bigint[]) AS t(a, b))
        SELECT p.a, p.b, x.bin, x.speed AS sa, y.speed AS sb, x.lat AS lat_a, x.lon AS lon_a,
               y.lat AS lat_b, y.lon AS lon_b, {_dist_sql("x", "y")} AS d
        FROM p JOIN cw_bins x ON x.mmsi = p.a JOIN cw_bins y ON y.mmsi = p.b AND y.bin = x.bin
        ORDER BY p.a, p.b, x.bin
        """,
        [a for a, _ in pairs],
        [b for _, b in pairs],
    )
    by_pair: dict[tuple[int, int], list] = {}
    for r in rows:
        by_pair.setdefault((r["a"], r["b"]), []).append(r)
    out = []
    for (a, b), rs in by_pair.items():
        obs = [
            BinObs(
                bin=r["bin"],
                dist_m=float(r["d"]),
                slow=(r["sa"] is None or r["sa"] < MAX_SPEED_KN)
                and (r["sb"] is None or r["sb"] < MAX_SPEED_KN),
            )
            for r in rs
        ]
        for e in split_episodes(obs):
            if not qualifies(e):
                continue
            inside = [
                r for r in rs if e.start <= r["bin"] <= e.end and float(r["d"]) <= ANTENNA_MAX_M
            ]
            out.append(_encounter_record(a, b, e, inside, vessels, fp))
    return out


def _encounter_record(
    a: int, b: int, e: Episode, rs: list, vessels: dict[int, dict], fp: Footprint
) -> dict:
    va, vb = vessels.get(a, {}), vessels.get(b, {})
    d = [float(r["d"]) for r in rs]
    lat = statistics.fmean([(r["lat_a"] + r["lat_b"]) / 2 for r in rs])
    lon = statistics.fmean([(r["lon_a"] + r["lon_b"]) / 2 for r in rs])
    return {
        "kind": "encounter",
        "ship_a": _ship(a, va),
        "ship_b": _ship(b, vb),
        "start": e.start.isoformat(),
        "end": (e.end + timedelta(minutes=BIN_MIN)).isoformat(),
        "duration_h": round(e.duration_min / 60, 2),
        "bins_both_heard": len(e.close),
        "both_heard_frac": round(e.both_heard_frac, 2),
        "antenna_distance_m": {
            "median": round(statistics.median(d), 1),
            "min": round(min(d), 1),
            "max": round(max(d), 1),
            "sd": round(e.distance_sd, 1),
        },
        "lat": round(lat, 5),
        "lon": round(lon, 5),
        "length_rule": length_rule(
            va.get("ship_type"), va.get("length_m"), vb.get("ship_type"), vb.get("length_m")
        ),
        "any_listed": bool(va.get("listed") or vb.get("listed")),
        "near_coverage_edge": fp.near_edge(lat, lon),
    }


def _ship(mmsi: int, v: dict) -> dict:
    return {
        "mmsi": mmsi,
        "imo": v.get("imo"),
        "name": v.get("name"),
        "ship_type": v.get("ship_type"),
        "length_m": v.get("length_m"),
        "listed": v.get("listed"),
    }


async def find_gaps(conn, fp: Footprint, vessels: dict[int, dict], listed: set[int]) -> list[dict]:
    rows = await conn.fetch(
        f"""
        WITH o AS (
          SELECT mmsi, bin, lat, lon, speed, n,
                 lag(bin) OVER w AS pbin, lag(lat) OVER w AS plat, lag(lon) OVER w AS plon,
                 lag(speed) OVER w AS pspeed
          FROM cw_bins WINDOW w AS (PARTITION BY mmsi ORDER BY bin)
        )
        SELECT * FROM o
        WHERE pbin IS NOT NULL AND bin - pbin >= make_interval(mins => $1 + {BIN_MIN})
          AND mmsi = ANY($2::bigint[])
        """,
        GAP_MIN_MINUTES,
        [m for m, v in vessels.items() if v.get("ship_type") == TANKER or m in listed],
    )
    out = []
    for r in rows:
        gap_start = r["pbin"] + timedelta(minutes=BIN_MIN)
        gap_end = r["bin"]
        checks = await _gap_checks(conn, r, gap_start, gap_end, fp, vessels)
        v = vessels.get(r["mmsi"], {})
        near = await _last_known_neighbours(conn, r, gap_start, gap_end, vessels)
        out.append(
            {
                "kind": "gap",
                "ship": _ship(r["mmsi"], v),
                "last_heard": gap_start.isoformat(),
                "heard_again": gap_end.isoformat(),
                "gap_h": round((gap_end - gap_start).total_seconds() / 3600, 2),
                "last_lat": round(r["plat"], 5),
                "last_lon": round(r["plon"], 5),
                "last_speed_kn": None if r["pspeed"] is None else round(float(r["pspeed"]), 1),
                "again_lat": round(r["lat"], 5),
                "again_lon": round(r["lon"], 5),
                "moved_km": round(_haversine_km(r["plat"], r["plon"], r["lat"], r["lon"]), 1),
                "checks": checks,
                "counts": gap_counts(checks),
                "last_known_proximity": near,
            }
        )
    return out


async def _gap_checks(conn, r, gap_start, gap_end, fp: Footprint, vessels) -> dict[str, Any]:
    n_bins = max(1, int((gap_end - gap_start).total_seconds() // (BIN_MIN * 60)))
    running = await conn.fetchval(
        "SELECT count(*) FROM cw_running WHERE bin >= $1 AND bin < $2 AND n > 0", gap_start, gap_end
    )
    before = await conn.fetch(
        "SELECT bin, n FROM cw_bins WHERE mmsi = $1 AND bin < $2 AND bin >= $2 - interval '3 hours' ORDER BY bin",
        r["mmsi"],
        gap_start,
    )
    # bins heard in the 3 h before: 18 possible
    steady = len(before) >= 12
    my_type = vessels.get(r["mmsi"], {}).get("ship_type")
    comparable = [TANKER, "cargo"] if my_type in (TANKER, "cargo") else [my_type]
    hours = await conn.fetch(
        f"""
        SELECT date_trunc('hour', b.bin) AS h, count(DISTINCT b.mmsi) AS ships
        FROM cw_bins b JOIN vessels v ON v.mmsi = b.mmsi
        WHERE b.bin >= $1 AND b.bin < $2 AND b.mmsi <> $3 AND v.ship_type = ANY($6::text[])
          AND ST_DWithin(ST_SetSRID(ST_MakePoint(b.lon, b.lat), 4326)::geography,
                         ST_SetSRID(ST_MakePoint($4, $5), 4326)::geography, {NEIGHBOUR_RADIUS_M})
        GROUP BY 1
        """,
        gap_start,
        gap_end,
        r["mmsi"],
        r["plon"],
        r["plat"],
        comparable,
    )
    gap_hours = max(1, int(-(-(gap_end - gap_start).total_seconds() // 3600)))
    good_hours = sum(1 for h in hours if h["ships"] >= MIN_COMPARABLE_NEIGHBOURS)
    distinct = await conn.fetchval(
        f"""
        SELECT count(DISTINCT b.mmsi) FROM cw_bins b JOIN vessels v ON v.mmsi = b.mmsi
        WHERE b.bin >= $1 AND b.bin < $2 AND b.mmsi <> $3 AND v.ship_type = ANY($6::text[])
          AND ST_DWithin(ST_SetSRID(ST_MakePoint(b.lon, b.lat), 4326)::geography,
                         ST_SetSRID(ST_MakePoint($4, $5), 4326)::geography, {NEIGHBOUR_RADIUS_M})
        """,
        gap_start,
        gap_end,
        r["mmsi"],
        r["plon"],
        r["plat"],
        comparable,
    )
    near_edge = fp.near_edge(r["plat"], r["plon"]) or fp.near_edge(r["lat"], r["lon"])
    return {
        "collector_running": running / n_bins >= COLLECTOR_MIN_BIN_FRAC,
        "collector_bins_frac": round(running / n_bins, 2),
        "steady_before": steady,
        "bins_heard_3h_before": len(before),
        "comparable_neighbours_kept_reporting": good_hours / gap_hours >= MIN_NEIGHBOUR_HOUR_FRAC,
        "comparable_neighbours_distinct": int(distinct or 0),
        "hours_with_3plus_neighbours_frac": round(good_hours / gap_hours, 2),
        "near_coverage_edge": near_edge,
        "moving_when_last_heard": r["pspeed"] is not None and r["pspeed"] >= MAX_SPEED_KN,
    }


async def _last_known_neighbours(conn, r, gap_start, gap_end, vessels) -> list[dict]:
    rows = await conn.fetch(
        f"""
        SELECT b.mmsi, count(*) AS bins, min(b.bin) AS first, max(b.bin) AS last,
               percentile_cont(0.5) WITHIN GROUP (ORDER BY ST_Distance(
                 ST_SetSRID(ST_MakePoint(b.lon, b.lat), 4326)::geography,
                 ST_SetSRID(ST_MakePoint($4, $5), 4326)::geography)) AS median_m
        FROM cw_bins b
        WHERE b.bin >= $1 AND b.bin < $2 AND b.mmsi <> $3
          AND ST_DWithin(ST_SetSRID(ST_MakePoint(b.lon, b.lat), 4326)::geography,
                         ST_SetSRID(ST_MakePoint($4, $5), 4326)::geography, {ANTENNA_MAX_M})
          AND (b.speed IS NULL OR b.speed < {MAX_SPEED_KN})
        GROUP BY b.mmsi HAVING count(*) >= {GAP_MIN_MINUTES // BIN_MIN}
        """,
        gap_start,
        gap_end,
        r["mmsi"],
        r["plon"],
        r["plat"],
    )
    return [
        {
            "ship": _ship(x["mmsi"], vessels.get(x["mmsi"], {})),
            "bins": x["bins"],
            "first": x["first"].isoformat(),
            "last": (x["last"] + timedelta(minutes=BIN_MIN)).isoformat(),
            "median_distance_to_last_known_m": round(float(x["median_m"]), 1),
        }
        for x in rows
    ]


def _haversine_km(lat1, lon1, lat2, lon2) -> float:
    from math import asin, cos, radians, sin, sqrt

    p1, p2 = radians(lat1), radians(lat2)
    a = sin((p2 - p1) / 2) ** 2 + cos(p1) * cos(p2) * sin(radians(lon2 - lon1) / 2) ** 2
    return 2 * 6371.0 * asin(sqrt(a))


async def run(
    db_url: str,
    lengths_url: str | None,
    fp: Footprint,
    start: datetime,
    end: datetime,
    watchlist: Path,
    gfw_snapshot: Path | None,
) -> dict:
    conn = await asyncpg.connect(db_url)
    try:
        tx = conn.transaction()
        await tx.start()
        try:
            listed = await listed_ships(conn, watchlist, gfw_snapshot)
            vessels = {
                r["mmsi"]: dict(r)
                for r in await conn.fetch("SELECT mmsi, imo, name, ship_type FROM vessels")
            }
            for m, info in listed.items():
                vessels.setdefault(m, {"mmsi": m})["listed"] = info
            if lengths_url:
                lconn = await asyncpg.connect(lengths_url)
                try:
                    for r in await lconn.fetch(
                        "SELECT mmsi, length_m FROM vessels WHERE length_m IS NOT NULL"
                    ):
                        if r["mmsi"] in vessels:
                            vessels[r["mmsi"]]["length_m"] = float(r["length_m"])
                finally:
                    await lconn.close()
            await _prepare(conn, fp, start, end)
            encounters = await find_encounters(conn, vessels, fp)
            gaps = await find_gaps(conn, fp, vessels, set(listed))
            heard_listed = await conn.fetch(
                "SELECT DISTINCT mmsi FROM cw_bins WHERE mmsi = ANY($1::bigint[])", list(listed)
            )
        finally:
            await tx.rollback()
    finally:
        await conn.close()
    ships = {s["mmsi"] for e in encounters for s in (e["ship_a"], e["ship_b"])}
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "window": [start.isoformat(), end.isoformat()],
        "footprint": fp.__dict__,
        "thresholds": {
            k: v
            for k, v in globals().items()
            if k.isupper() and isinstance(v, int | float) and k != "TANKER"
        },
        "listed_ships_heard_anywhere": {str(m): listed[m] for m in listed},
        "listed_ships_in_footprint": [r["mmsi"] for r in heard_listed],
        "summary": {
            "encounters": len(encounters),
            "encounter_pairs": len(
                {(e["ship_a"]["mmsi"], e["ship_b"]["mmsi"]) for e in encounters}
            ),
            "encounter_ships": len(ships),
            "encounters_both_tankers": sum(
                e["ship_a"]["ship_type"] == TANKER and e["ship_b"]["ship_type"] == TANKER
                for e in encounters
            ),
            "encounters_imo_both": sum(
                bool(e["ship_a"]["imo"] and e["ship_b"]["imo"]) for e in encounters
            ),
            "encounter_ships_with_length": sum(
                1 for m in ships if vessels.get(m, {}).get("length_m")
            ),
            "encounters_length_rule_pass": sum(e["length_rule"] is True for e in encounters),
            "encounters_length_rule_unknown": sum(e["length_rule"] is None for e in encounters),
            "encounters_with_listed_ship": sum(e["any_listed"] for e in encounters),
            "gaps": len(gaps),
            "gaps_that_count": sum(g["counts"] for g in gaps),
            "gaps_near_coverage_edge": sum(g["checks"]["near_coverage_edge"] for g in gaps),
            "gaps_collector_down": sum(not g["checks"]["collector_running"] for g in gaps),
            "last_known_proximity_events": sum(len(g["last_known_proximity"]) for g in gaps),
            "last_known_proximity_in_counting_gaps": sum(
                len(g["last_known_proximity"]) for g in gaps if g["counts"]
            ),
        },
        "encounters": encounters,
        "gaps": gaps,
    }


def _main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument(
        "--db",
        default=os.environ.get(
            "DATABASE_URL", "postgresql://shiptracker:shiptracker@localhost:5433/shiptracker"
        ),
    )
    ap.add_argument(
        "--lengths-db",
        default=None,
    )
    ap.add_argument("--start", default="2026-09-19T00:00:00+00:00")
    ap.add_argument("--end", default="2026-10-01T00:00:00+00:00")
    ap.add_argument("--bbox", default="1.0,2.0,103.0,105.0", help="min_lat,max_lat,min_lon,max_lon")
    ap.add_argument("--edge-lon", type=float, default=104.2)
    ap.add_argument(
        "--watchlist", default=str(Path(__file__).resolve().parents[2] / "watchlist.yaml")
    )
    ap.add_argument(
        "--gfw-snapshot",
        default=str(Path(__file__).resolve().parents[2] / "outputs/fleet/identities"),
    )
    ap.add_argument("--out", default=str(Path(__file__).resolve().parents[2] / "outputs/cases/sep"))
    a = ap.parse_args()
    lat0, lat1, lon0, lon1 = map(float, a.bbox.split(","))
    fp = Footprint(lat0, lat1, lon0, lon1, a.edge_lon)
    result = asyncio.run(
        run(
            a.db,
            a.lengths_db or None,
            fp,
            datetime.fromisoformat(a.start),
            datetime.fromisoformat(a.end),
            Path(a.watchlist),
            Path(a.gfw_snapshot) if a.gfw_snapshot else None,
        )
    )
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "cases.json").write_text(json.dumps(result, indent=1, default=str))
    print(json.dumps(result["summary"], indent=1))
    print(
        "listed ships heard:",
        len(result["listed_ships_heard_anywhere"]),
        "in footprint:",
        len(result["listed_ships_in_footprint"]),
    )


if __name__ == "__main__":
    _main()
