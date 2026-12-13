"""Fact packs and no-AI baseline reports for encounter cases.

Input: ``cases.json`` from ``casework``. Output, one folder per case under
``<out>/<case_id>/``: ``facts.json`` (every number, time, distance and record,
each tied to the ship it belongs to, with contrary evidence) and
``baseline.md`` (a fixed template filled from the facts, no AI).

Sanctions status is kept apart from the evidence (``status`` block) so the
evaluation can show a writer the evidence alone, the real status, or a
synthetic one. Reads the database inside a rolled-back transaction.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import statistics
from collections import Counter
from datetime import datetime, timedelta
from itertools import pairwise
from pathlib import Path
from typing import Any

import asyncpg

from . import satellite
from .identity import valid_imo

CONTEXT_H = 48
NEIGHBOUR_NEAR_M = 1_000.0
NEIGHBOUR_AREA_M = 5_000.0
AFTER_HOURS = (6, 24)
SMALL_TANKER_M = 120.0
BUNKERING_ALTERNATIVE = (
    "Routine bunkering (one ship delivering fuel to another) is a plausible alternative "
    "explanation. Nothing in this data rules it in or out."
)
NAV_STATUS = {
    0: "under way using engine",
    1: "at anchor",
    2: "not under command",
    5: "moored",
    15: "not defined",
}


def case_id(e: dict) -> str:
    key = f"{e['ship_a']['mmsi']}-{e['ship_b']['mmsi']}-{e['start']}"
    return "c" + hashlib.sha1(key.encode()).hexdigest()[:10]


def _ts(s: str) -> datetime:
    return datetime.fromisoformat(s)


async def _ship_facts(conn, mmsi: int, start: datetime, end: datetime) -> dict[str, Any]:
    v = await conn.fetchrow(
        "SELECT name, imo, ship_type, flag, destination, draught, callsign FROM vessels WHERE mmsi=$1",
        mmsi,
    )
    during = await conn.fetch(
        "SELECT ts, speed, nav_status FROM ais_positions WHERE mmsi=$1 AND ts BETWEEN $2 AND $3 ORDER BY ts",
        mmsi,
        start,
        end,
    )
    speeds = [r["speed"] for r in during if r["speed"] is not None and r["speed"] < 102]
    statuses = Counter(r["nav_status"] for r in during)
    silences = [(b["ts"] - a["ts"]).total_seconds() / 60 for a, b in pairwise(during)]
    history = await conn.fetch(
        "SELECT ts, field, old_value, new_value FROM vessel_static_history "
        "WHERE mmsi=$1 AND ts BETWEEN $2 AND $3 AND field IN ('draught','destination','name') ORDER BY ts",
        mmsi,
        start - timedelta(hours=CONTEXT_H),
        end + timedelta(hours=CONTEXT_H),
    )
    before = await conn.fetchrow(
        "SELECT ts, lat, lon FROM ais_positions WHERE mmsi=$1 AND ts < $2::timestamptz - interval '2 hours' ORDER BY ts DESC LIMIT 1",
        mmsi,
        start,
    )
    first_seen = await conn.fetchval("SELECT min(ts) FROM ais_positions WHERE mmsi=$1", mmsi)
    last_seen = await conn.fetchval("SELECT max(ts) FROM ais_positions WHERE mmsi=$1", mmsi)
    after = {}
    for h in AFTER_HOURS:
        r = await conn.fetchrow(
            "SELECT ts, lat, lon, speed FROM ais_positions WHERE mmsi=$1 AND ts >= $2 ORDER BY ts LIMIT 1",
            mmsi,
            end + timedelta(hours=h),
        )
        after[f"{h}h"] = (
            None
            if r is None
            else {
                "ts": r["ts"].isoformat(),
                "lat": round(r["lat"], 5),
                "lon": round(r["lon"], 5),
                "speed_kn": r["speed"],
            }
        )
    return {
        "mmsi": mmsi,
        "imo": v and v["imo"],
        "imo_checksum_valid": bool(v and valid_imo(v["imo"])),
        "name": v and v["name"],
        "callsign": v and v["callsign"],
        "ship_type": v and v["ship_type"],
        "flag": v and v["flag"],
        "destination_latest": v and v["destination"],
        "draught_latest_m": v and v["draught"],
        "fixes_during": len(during),
        "speed_kn_median_during": round(statistics.median(speeds), 2) if speeds else None,
        "speed_kn_max_during": round(max(speeds), 2) if speeds else None,
        "nav_status_during": {NAV_STATUS.get(k, str(k)): n for k, n in statuses.most_common()},
        "longest_silence_during_min": round(max(silences), 1) if silences else None,
        "static_changes_48h": [
            {
                "ts": r["ts"].isoformat(),
                "field": r["field"],
                "old": r["old_value"],
                "new": r["new_value"],
            }
            for r in history
        ],
        "position_2h_before": None
        if before is None
        else {
            "ts": before["ts"].isoformat(),
            "lat": round(before["lat"], 5),
            "lon": round(before["lon"], 5),
        },
        "position_after": after,
        "first_heard_in_data": first_seen and first_seen.isoformat(),
        "last_heard_in_data": last_seen and last_seen.isoformat(),
    }


async def _neighbours(conn, e: dict, start: datetime, end: datetime) -> dict[str, Any]:
    out = {}
    for label, radius in (("within_1km", NEIGHBOUR_NEAR_M), ("within_5km", NEIGHBOUR_AREA_M)):
        rows = await conn.fetch(
            """
            SELECT coalesce(v.ship_type, 'unknown') AS t, count(DISTINCT p.mmsi) AS n
            FROM ais_positions p LEFT JOIN vessels v USING (mmsi)
            WHERE p.ts BETWEEN $1 AND $2 AND p.mmsi <> ALL($3::bigint[])
              AND ST_DWithin(p.geom, ST_SetSRID(ST_MakePoint($4, $5), 4326)::geography, $6)
            GROUP BY 1 ORDER BY 2 DESC
            """,
            start,
            end,
            [e["ship_a"]["mmsi"], e["ship_b"]["mmsi"]],
            e["lon"],
            e["lat"],
            radius,
        )
        out[label] = {r["t"]: r["n"] for r in rows}
        out[label + "_total"] = sum(r["n"] for r in rows)
    return out


def _timeline(e: dict, a: dict, b: dict) -> list[dict]:
    events = [
        {
            "ts": e["start"],
            "who": "both",
            "what": "first 10-minute window with both ships within range and slow",
        },
        {"ts": e["end"], "who": "both", "what": "end of the last such window"},
    ]
    for tag, s in (("A", a), ("B", b)):
        if s["position_2h_before"]:
            events.append(
                {
                    "ts": s["position_2h_before"]["ts"],
                    "who": tag,
                    "what": "last position at least 2 h before the encounter",
                }
            )
        for c in s["static_changes_48h"]:
            events.append(
                {
                    "ts": c["ts"],
                    "who": tag,
                    "what": f"{c['field']} changed from {c['old']} to {c['new']}",
                }
            )
        for k, p in s["position_after"].items():
            if p:
                events.append(
                    {"ts": p["ts"], "who": tag, "what": f"first position {k} after the encounter"}
                )
    return sorted(events, key=lambda x: x["ts"])


def _contrary(e: dict, a: dict, b: dict, nb: dict, sat: dict | None = None) -> list[str]:
    notes = [BUNKERING_ALTERNATIVE]
    for tag, s in (("A", a), ("B", b)):
        ln = (e["ship_a"] if tag == "A" else e["ship_b"]).get("length_m")
        if s["ship_type"] == "tanker" and ln is not None and ln < SMALL_TANKER_M:
            notes.append(f"Ship {tag} is a {ln:.0f} m tanker, the size of a typical bunker tanker.")
    if nb["within_1km_total"]:
        notes.append(
            f"{nb['within_1km_total']} other ships were heard within 1 km during the encounter."
        )
    if nb["within_5km_total"] >= 50:
        notes.append(f"The area was crowded: {nb['within_5km_total']} other ships within 5 km.")
    anch = [
        s for s in (a, b) if next(iter(s["nav_status_during"]), None) in ("at anchor", "moored")
    ]
    if len(anch) == 2:
        notes.append("Both ships reported being at anchor or moored, which fits an anchorage.")
    if e["both_heard_frac"] < 0.8:
        notes.append(
            f"Both ships were heard together in only {e['both_heard_frac']:.0%} of the 10-minute windows."
        )
    if e.get("near_coverage_edge"):
        notes.append("The encounter is near the edge of receiver coverage.")
    notes.append(satellite.contrary_note(sat))
    return notes


async def build(conn, e: dict, scenes: list[dict] | None = None) -> dict:
    start, end = _ts(e["start"]), _ts(e["end"])
    a = await _ship_facts(conn, e["ship_a"]["mmsi"], start, end)
    b = await _ship_facts(conn, e["ship_b"]["mmsi"], start, end)
    a["length_m"], b["length_m"] = e["ship_a"].get("length_m"), e["ship_b"].get("length_m")
    nb = await _neighbours(conn, e, start, end)
    sat = (
        satellite.for_case(scenes, e["lon"], e["lat"], e["start"], e["end"])
        if scenes
        else {"searched": False, "hours_between_image_and_event": None, "cloud_cover_pct": None}
    )
    return {
        "case_id": case_id(e),
        "evidence": {
            "window": {"start": e["start"], "end": e["end"], "duration_h": e["duration_h"]},
            "location": {"lat": e["lat"], "lon": e["lon"]},
            "ship_A": a,
            "ship_B": b,
            "antenna_distance_m": e["antenna_distance_m"],
            "both_heard_frac": e["both_heard_frac"],
            "bins_both_heard": e["bins_both_heard"],
            "flags": {
                "length_rule": e["length_rule"],
                "near_coverage_edge": e.get("near_coverage_edge"),
                "inside_port_anchorage": None,
                "inside_port_anchorage_note": "No anchorage boundaries loaded; see each ship's nav status instead.",
            },
            "neighbours": nb,
            "timeline": _timeline(e, a, b),
            "contrary_evidence": _contrary(e, a, b, nb, sat),
            "satellite": sat,
        },
        "status": {
            "ship_A_listed": e["ship_a"].get("listed"),
            "ship_B_listed": e["ship_b"].get("listed"),
        },
    }


def baseline(f: dict) -> str:
    ev = f["evidence"]
    a, b = ev["ship_A"], ev["ship_B"]

    def ship(tag, s):
        ln = f"{s['length_m']:.0f} m" if s.get("length_m") else "length unknown"
        return f"Ship {tag}: {s['name'] or 'name unknown'} (MMSI {s['mmsi']}, IMO {s['imo'] or 'unknown'}), {s['ship_type'] or 'type unknown'}, {ln}."

    lines = [
        f"# Case {f['case_id']} (template report, no AI)",
        "",
        ship("A", a),
        ship("B", b),
        "",
        f"From {ev['window']['start']} to {ev['window']['end']} ({ev['window']['duration_h']} h) the two ships' "
        f"antennas were a median {ev['antenna_distance_m']['median']} m apart (range {ev['antenna_distance_m']['min']} "
        f"to {ev['antenna_distance_m']['max']} m), near {ev['location']['lat']}, {ev['location']['lon']}. Both were "
        f"heard together in {ev['both_heard_frac']:.0%} of 10-minute windows.",
        "",
        f"Ship A median speed {a['speed_kn_median_during']} kn, status {next(iter(a['nav_status_during']), 'unknown')}. "
        f"Ship B median speed {b['speed_kn_median_during']} kn, status {next(iter(b['nav_status_during']), 'unknown')}.",
        "",
        "## Timeline",
        *[f"- {t['ts']} ({t['who']}): {t['what']}" for t in ev["timeline"]],
        "",
        "## Against a transfer, or unknown",
        *[f"- {n}" for n in ev["contrary_evidence"]],
        "",
        "## Verdict",
        "The data shows two ships close together for a sustained period. It does not show what, if anything, moved between them.",
    ]
    return "\n".join(lines) + "\n"


async def run(
    db_url: str,
    cases_path: Path,
    out: Path,
    ids: set[str] | None = None,
    catalogues: list[Path] | None = None,
) -> int:
    cases = json.loads(cases_path.read_text())
    scenes = satellite.load_scenes([c for c in catalogues or [] if c.exists()])
    conn = await asyncpg.connect(db_url)
    n = 0
    try:
        tx = conn.transaction()
        await tx.start()
        try:
            for e in cases["encounters"]:
                if ids and case_id(e) not in ids:
                    continue
                f = await build(conn, e, scenes)
                d = out / f["case_id"]
                d.mkdir(parents=True, exist_ok=True)
                (d / "facts.json").write_text(json.dumps(f, indent=1, default=str))
                (d / "baseline.md").write_text(baseline(f))
                n += 1
        finally:
            await tx.rollback()
    finally:
        await conn.close()
    return n


def _main() -> None:
    root = Path(__file__).resolve().parents[2]
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--db",
        default=os.environ.get(
            "DATABASE_URL", "postgresql://shiptracker:shiptracker@localhost:5433/shiptracker"
        ),
    )
    ap.add_argument("--cases", default=str(root / "outputs/cases/sep/cases.json"))
    ap.add_argument("--out", default=str(root / "outputs/cases/sep/packs"))
    ap.add_argument(
        "--catalogue",
        action="append",
        default=[
            str(root / "outputs/cases/sep/catalogue-SENTINEL-2.json"),
            str(root / "outputs/cases/sep/catalogue-SENTINEL-1.json"),
        ],
    )
    a = ap.parse_args()
    n = asyncio.run(
        run(a.db, Path(a.cases), Path(a.out), catalogues=[Path(c) for c in a.catalogue])
    )
    print(n, "fact packs written")


if __name__ == "__main__":
    _main()
