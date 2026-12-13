"""Read-only API for leads (encounter cases) and the demo's opening ship.

Mounted by ``api_only`` on 127.0.0.1. With ``record=1`` every response is
masked on the server: the unlisted ship is "Vessel B" with no name, MMSI, IMO
or flag; times are seconds from first contact (T+0); no coordinates appear in
any text field. Map tracks still carry positions, because the map has to draw
them, but they carry no identities or absolute times.

Case files: until an AI report exists for a lead
(``outputs/cases/sep/reports/<id>.json``), the drawer shows sentences built
from the fact pack by a fixed template, each tied to its source.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from . import db, hormuz

ROOT = Path(__file__).resolve().parents[2]
OUTPUTS = Path(os.environ.get("SHIP_TRACKER_OUTPUTS") or ROOT / "outputs")
PACKS = OUTPUTS / "cases" / "sep" / "packs"
REPORTS = OUTPUTS / "cases" / "sep" / "reports"
DECISIONS = OUTPUTS / "cases" / "decisions.jsonl"
DEMO = OUTPUTS / "cases" / "demo_cases.json"
HORMUZ = OUTPUTS / "cases" / "hormuz"
DEFAULT_HORMUZ_CASE = "h9293155"
MISSING_DATA = (
    "Case data not found under outputs/cases/hormuz. This is a source-only checkout: "
    "the recordings and case packs are not in Git. See README, 'Data prerequisites'."
)
IMPLAUSIBLE_KN = 30  # no tanker sails this fast; a higher reading is likely bad data
COVERAGE_EDGE_LON = 104.2
TRACK_PAD_H = 6
OPENING = {
    "mmsi": 350632000,
    "listed_name": "NEXO",
    "listed_mmsi": 629009304,
    "listed_flag": "Gambia",
    "broadcast_name": "EXONAVE",
    "broadcast_flag": "Panama",
    "imo": 9014456,
    "ofac": {
        "program": "IRAN-EO13902",
        "designated": "2025-11-25",
        "linked_to": "SERIFOS MARITIME AND TRADING S.A.",
        "source": "https://www.govinfo.gov/content/pkg/FR-2025-11-25/pdf/2025-20971.pdf",
    },
    "window": ["2026-09-20T12:00:00+00:00", "2026-09-25T06:00:00+00:00"],
}

router = APIRouter(prefix="/api")


class Decision(BaseModel):
    decision: str  # escalate | dismiss | needs_evidence | undo
    note: str | None = None


def _pack(case_id: str) -> dict:
    if "/" in case_id or ".." in case_id:
        raise HTTPException(404, "no such lead")
    for root in (PACKS, HORMUZ / "packs"):
        p = root / case_id / "facts.json"
        if p.is_file():
            return json.loads(p.read_text())
    raise HTTPException(404, "no such lead")


def _demo() -> dict:
    return json.loads(DEMO.read_text()) if DEMO.is_file() else {}


def _rel(ts: str | datetime, t0: datetime) -> float:
    t = datetime.fromisoformat(ts) if isinstance(ts, str) else ts
    return round((t - t0).total_seconds())


def _fmt_rel(seconds: float) -> str:
    h = seconds / 3600
    return f"T{'+' if h >= 0 else '-'}{abs(h):.1f} h"


def _label(f: dict, tag: str, record: bool) -> str:
    s, listed = f["evidence"][f"ship_{tag}"], f["status"].get(f"ship_{tag}_listed")
    if listed:
        return f"{s['name']} (listed as {listed['listed_name']})"
    if record:
        return "Vessel B" if tag == "B" or f["status"].get("ship_B_listed") else "Vessel A"
    return s.get("name") or f"MMSI {s['mmsi']}"


def _sentences(f: dict, record: bool) -> list[dict]:
    """Template case file: one claim per sentence, each pointing at its evidence."""
    ev = f["evidence"]
    t0 = datetime.fromisoformat(ev["window"]["start"])
    a, b = _label(f, "A", record), _label(f, "B", record)
    d = ev["antenna_distance_m"]
    when = "at T+0" if record else ev["window"]["start"][:16].replace("T", " ") + " UTC"
    out = [
        {
            "id": "s1",
            "text": f"{a} and {b} came within {d['min']:.0f} m of each other {when} and stayed close for "
            f"{ev['window']['duration_h']:.1f} hours.",
            "source": {
                "kind": "ais",
                "label": "AIS points",
                "layer": "encounter",
                "detail": f"{ev['bins_both_heard']} ten-minute windows with both ships heard",
            },
        },
        {
            "id": "s2",
            "text": f"Their reported positions stayed a median {d['median']:.0f} m apart, varying by {d['sd']:.0f} m, "
            "which is steady enough to be alongside or anchored together.",
            "source": {
                "kind": "ais",
                "label": "AIS points",
                "layer": "closest",
                "detail": f"range {d['min']:.0f} to {d['max']:.0f} m",
            },
        },
        {
            "id": "s3",
            "text": f"Both ships were heard together in {ev['both_heard_frac']:.0%} of the ten-minute windows; "
            "the rest are gaps, shown hatched, not filled in.",
            "source": {
                "kind": "ais",
                "label": "AIS points",
                "layer": "gaps",
                "detail": "gaps are never interpolated",
            },
        },
    ]
    for tag, name in (("A", a), ("B", b)):
        for c in ev[f"ship_{tag}"]["static_changes_48h"]:
            if c["field"] == "draught" and c["old"] and c["new"]:
                try:
                    old, new = float(c["old"]), float(c["new"])
                except ValueError:
                    continue
                if abs(new - old) >= 0.5:
                    t = (
                        _fmt_rel(_rel(c["ts"], t0))
                        if record
                        else c["ts"][:16].replace("T", " ") + " UTC"
                    )
                    out.append(
                        {
                            "id": f"s{len(out) + 1}",
                            "text": f"{name} reported its draught {'deeper' if new > old else 'shallower'}, "
                            f"{old:.1f} m to {new:.1f} m, at {t}. Draught is typed in by the crew.",
                            "source": {
                                "kind": "ais",
                                "label": "AIS static report",
                                "layer": f"ship{tag}",
                                "detail": "self-reported, not measured",
                            },
                        }
                    )
                    break
    out.append(
        {
            "id": f"s{len(out) + 1}",
            "text": "Routine bunkering is a plausible explanation; nothing here shows what, if anything, moved between them.",
            "source": {
                "kind": "note",
                "label": "Alternative",
                "layer": "encounter",
                "detail": "contrary evidence",
            },
        }
    )
    return out


def _masked(f: dict, record: bool) -> dict:
    ev = f["evidence"]
    t0 = datetime.fromisoformat(ev["window"]["start"])
    ships = {}
    for tag in ("A", "B"):
        s = ev[f"ship_{tag}"]
        listed = f["status"].get(f"ship_{tag}_listed")
        hide = record and not listed
        ships[tag] = {
            "label": _label(f, tag, record),
            "listed": bool(listed),
            "listed_name": listed and listed["listed_name"],
            "mmsi": None if hide else s["mmsi"],
            "imo": None if hide else s["imo"],
            "flag": None if hide else s["flag"],
            "ship_type": s["ship_type"],
            "length_m": s.get("length_m"),
            "speed_kn_median": s["speed_kn_median_during"],
            "nav_status": next(iter(s["nav_status_during"]), None),
        }
    report = REPORTS / f"{f['case_id']}.json"
    rep = json.loads(report.read_text()) if report.is_file() else None
    return {
        "id": f["case_id"],
        "record": record,
        "t0": None if record else ev["window"]["start"],
        "duration_h": ev["window"]["duration_h"],
        "ships": ships,
        "distance_m": ev["antenna_distance_m"],
        "both_heard_frac": ev["both_heard_frac"],
        "near_coverage_edge": ev["flags"]["near_coverage_edge"],
        "satellite": _sat(ev["satellite"], record),
        "contrary": ev["contrary_evidence"],
        "timeline": [
            {
                "t": _rel(x["ts"], t0),
                "label": _fmt_rel(_rel(x["ts"], t0)) if record else x["ts"][:16].replace("T", " "),
                "who": x["who"],
                "what": x["what"]
                if not (record and "destination" in x["what"])
                else "destination changed",
            }
            for x in ev["timeline"]
        ],
        "author": "ai" if rep else "template",
        "sentences": rep["sentences"] if rep else _sentences(f, record),
        "checker_cuts": rep.get("checker_cuts", []) if rep else [],
        "decision": _last_decision(f["case_id"]),
    }


def _last_decision(case_id: str) -> str | None:
    if not DECISIONS.is_file():
        return None
    last = None
    for line in DECISIONS.read_text().splitlines():
        d = json.loads(line)
        if d["case"] == case_id:
            last = None if d["decision"] == "undo" else d["decision"]
    return last


@router.get("/leads")
async def leads(record: int = 0) -> dict[str, Any]:
    demo = _demo()
    out = []
    for p in sorted(PACKS.glob("*/facts.json")):
        f = json.loads(p.read_text())
        out.append(
            {
                "id": f["case_id"],
                "title": f"{_label(f, 'A', bool(record))} and {_label(f, 'B', bool(record))}",
                "duration_h": f["evidence"]["window"]["duration_h"],
                "length_rule": f["evidence"]["flags"]["length_rule"],
                "decision": _last_decision(f["case_id"]),
            }
        )
    for p in sorted((HORMUZ / "packs").glob("*/facts.json")):
        f = json.loads(p.read_text())
        out.append(_identity_summary(f) | {"decision": _last_decision(f["case_id"])})
    return {"leads": out, "demo": demo.get("case_file")}


def _identity_summary(f: dict) -> dict[str, Any]:
    return {
        "id": f["case_id"],
        "title": _identity_title(f),
        "kind": "identity",
        "imo": f["imo"],
        "listed_name": f["listing"]["name"],
        "broadcast_name": _ais_name(f["evidence"]["broadcast"]),
        "name_differs": f["evidence"].get("name_differs", True),
    }


@router.get("/leads/{case_id}")
async def lead(case_id: str, record: int = 0) -> dict[str, Any]:
    f = _pack(case_id)
    if f.get("kind") == "identity":
        return _identity_lead(f, bool(record))
    return _masked(f, bool(record))


async def _track(pool, mmsi: int, start: datetime, end: datetime, t0: datetime) -> dict:
    rows = await pool.fetch(
        "SELECT ts, lat, lon, speed FROM ais_positions WHERE mmsi=$1 AND ts BETWEEN $2 AND $3 ORDER BY ts",
        mmsi,
        start,
        end,
    )
    pts = [[round(r["lon"], 5), round(r["lat"], 5), _rel(r["ts"], t0)] for r in rows]
    gaps = [[p[2], q[2]] for p, q in pairwise(pts) if q[2] - p[2] > 30 * 60]
    return {"points": pts, "gaps": gaps}


def _sat(sat: dict, record: bool) -> dict:
    """Recording copy keeps hours and cloud only: no product name, no clock time."""
    if not record:
        return sat
    keep = ("hours_between_image_and_event", "during_event", "cloud_cover_pct")
    out = {k: sat.get(k) for k in ("searched", "inspected", "cloud_note")}
    for kind in ("optical", "radar"):
        sc = sat.get(kind)
        out[kind] = sc and {k: sc[k] for k in keep}
    return out


def _image_t(sat: dict, t0: datetime, lo: float, hi: float) -> float | None:
    o = sat.get("optical")
    if not o:
        return None
    t = _rel(datetime.fromisoformat(o["image_time"].replace("Z", "+00:00")), t0)
    return t if lo <= t <= hi else None


@router.get("/leads/{case_id}/tracks")
async def lead_tracks(case_id: str, record: int = 0) -> dict[str, Any]:
    f = _pack(case_id)
    if f.get("kind") == "identity":
        raise HTTPException(404, "identity leads use the opening track")
    ev = f["evidence"]
    t0 = datetime.fromisoformat(ev["window"]["start"])
    t1 = datetime.fromisoformat(ev["window"]["end"])
    start, end = t0 - timedelta(hours=TRACK_PAD_H), t1 + timedelta(hours=TRACK_PAD_H)
    pool = await db.init_pool()
    ships = {}
    for tag in ("A", "B"):
        ships[tag] = await _track(pool, ev[f"ship_{tag}"]["mmsi"], start, end, t0)
        ships[tag]["listed"] = bool(f["status"].get(f"ship_{tag}_listed"))
    mid = t0 + (t1 - t0) / 2
    others = await pool.fetch(
        """
        SELECT DISTINCT ON (mmsi) lon, lat FROM ais_positions
        WHERE ts BETWEEN $1 AND $2 AND mmsi <> ALL($3::bigint[])
          AND ST_DWithin(geom, ST_SetSRID(ST_MakePoint($4,$5),4326)::geography, 15000)
        ORDER BY mmsi, ts DESC
        """,
        mid - timedelta(minutes=30),
        mid + timedelta(minutes=30),
        [ev["ship_A"]["mmsi"], ev["ship_B"]["mmsi"]],
        ev["location"]["lon"],
        ev["location"]["lat"],
    )
    return {
        "range": [_rel(start, t0), _rel(end, t0)],
        "encounter": [0, _rel(t1, t0)],
        "ships": ships,
        "traffic": [[round(r["lon"], 4), round(r["lat"], 4)] for r in others],
        "coverage_edge_lon": COVERAGE_EDGE_LON,
        "center": [ev["location"]["lon"], ev["location"]["lat"]],
        "image_t": _image_t(ev["satellite"], t0, _rel(start, t0), _rel(end, t0)),
    }


def _ais_name(b: dict) -> str:
    return " / ".join(hormuz.broadcast_names(b)) or "no name sent"


def _identity_title(f: dict) -> str:
    li, ev = f["listing"], f["evidence"]
    if ev.get("name_differs", True):
        return f"{_ais_name(ev['broadcast'])}, listed as {li['name']}"
    return f"{_ais_name(ev['broadcast'])}, listed under the same name"


def _synthesized(b: dict) -> bool:
    return any(c.get("synthesized") for c in b.get("static_timeline", []))


SYNTHESIZED_NOTE = (
    "The feed marks these static reports as synthesized, so their order may not be reliable."
)


def _comparison(f: dict) -> dict[str, Any]:
    """OFAC listing name against the AIS name, with no claim about when or in what order."""
    ev, li = f["evidence"], f["listing"]
    b = ev["broadcast"]
    differs = ev.get("name_differs", True)
    synth = _synthesized(b)
    note = (
        "The OFAC listing and the AIS name differ. This does not show when, or in what order, "
        "any name change happened."
        if differs
        else "The AIS name matches the OFAC listing."
    )
    if synth:
        note += " " + SYNTHESIZED_NOTE
    return {
        "listed_name": li["name"],
        "listed_aka": li.get("aka") or [],
        "ais_names": hormuz.broadcast_names(b),
        "name_differs": differs,
        "static_reports": b.get("static_reports"),
        "static_reports_synthesized": synth,
        "note": note,
    }


def _speed(x: float | None) -> str:
    return "not sent" if x is None else f"{x:.1f} kn"


def _movement(tr: dict) -> str:
    """Speed and status as reported, kept apart. Direction only when the fixes show it."""
    med, mx, nav = tr["speed_kn_median"], tr["speed_kn_max"], tr["nav_status"]
    parts = []
    if med is not None:
        parts.append(
            f"Its reported speed had a median of {med:.1f} knots"
            + (f" and a maximum of {mx:.1f} knots." if tr["fixes"] > 1 and mx is not None else ".")
        )
    else:
        parts.append("It sent no speed.")
    parts.append(
        f"It reported its status as {', '.join(nav)}." if nav else "It sent no navigational status."
    )
    if tr["fixes"] > 1 and tr["first"] and tr["last"]:
        dlon = tr["last"][2] - tr["first"][2]
        if abs(dlon) > 0.2:
            parts.append(f"Its last position is {'west' if dlon < 0 else 'east'} of its first.")
    if mx is not None and mx > IMPLAUSIBLE_KN:
        parts.append(
            f"The maximum of {mx:.1f} knots is implausible for a tanker and is likely a bad reading."
        )
    stopped = {"at anchor", "moored"} & set(nav)
    if stopped and med is not None and med >= 3:
        parts.append(
            "The reported status and speed disagree, so neither shows that it stayed in one place."
        )
    return " ".join(parts)


def _identity_sentences(f: dict) -> list[dict]:
    """Template identity case: one claim per sentence, each with the rows it rests on."""
    ev, li = f["evidence"], f["listing"]
    b, tr, w = ev["broadcast"], ev["track"], ev["window"]
    differs = ev.get("name_differs", True)
    ais = _ais_name(b)
    synth = _synthesized(b)
    detail = (
        "IMO numbers stay with the hull for life; names do not. The names are compared, not dated."
    )
    if synth:
        detail += " " + SYNTHESIZED_NOTE
    rows = [
        ["OFAC listing", li["name"]],
        ["AIS name", ais],
        [
            "IMO, both",
            f"{f['imo']} (check digit {'valid' if f['imo_checksum_valid'] else 'INVALID'})",
        ],
        ["OFAC vessel type", li.get("vessel_type") or "not listed"],
        ["OFAC program", li["program"]],
        ["OFAC source", li["source"]],
        ["list read", li["retrieved_at"][:10]],
    ]
    if synth:
        rows.append(["static reports", "marked synthesized by the feed"])
    out = [
        {
            "id": "s1",
            "text": f"A ship sent IMO number {f['imo']} with the AIS name {ais}. "
            + (
                f"OFAC lists that IMO number under the name {li['name']}."
                if differs
                else "OFAC lists that IMO number under the same name."
            ),
            "source": {
                "kind": "match",
                "label": "OFAC list and AIS static report",
                "layer": "open",
                "detail": detail,
                "rows": rows,
            },
        }
    ]
    if li.get("mmsi") and b.get("mmsi") and li["mmsi"] != b["mmsi"]:
        country = b["mmsi_country"] or "a country not in our table"
        out.append(
            {
                "id": "s2",
                "text": f"Its MMSI country code points to {country}. "
                f"OFAC's entry lists the flag as {li['flag'] or 'not stated'}.",
                "source": {
                    "kind": "match",
                    "label": "OFAC list and AIS static report",
                    "layer": "open",
                    "detail": "the codes are typed into the transmitter; no registry was checked",
                    "rows": [
                        ["OFAC flag", li["flag"] or "not stated"],
                        ["OFAC MMSI", str(li["mmsi"])],
                        ["OFAC call sign", li["callsign"] or "none listed"],
                        ["AIS MMSI", str(b["mmsi"])],
                        ["MMSI country code", b["mmsi_country"] or "not in our table"],
                        ["AIS call sign", b["callsign"] or "none sent"],
                    ],
                },
            }
        )
    if tr["fixes"] >= 1:
        n_runs = len(w.get("runs") or []) or 1
        track_rows = [["positions", str(tr["fixes"])]]
        if tr["fixes"] > 1:
            track_rows.append(["span, first to last fix", f"{tr['hours']:.1f} h"])
        track_rows += [
            [
                "recording windows",
                f"{w['hours']:.1f} h total across {n_runs} window{'s' if n_runs > 1 else ''}",
            ],
            [
                "speed",
                f"median {_speed(tr['speed_kn_median'])}, max {_speed(tr['speed_kn_max'])}"
                if tr["speed_kn_median"] is not None
                else "not sent",
            ],
            ["status sent", ", ".join(tr["nav_status"]) or "none"],
        ]
        heard = (
            "The feed heard one position from it."
            if tr["fixes"] == 1
            else f"The feed heard {tr['fixes']} positions from it, "
            f"{tr['hours']:.1f} hours apart from first to last."
        )
        out.append(
            {
                "id": f"s{len(out) + 1}",
                "text": f"{heard} {_movement(tr)}",
                "source": {
                    "kind": "track",
                    "label": "AIS points",
                    "layer": "open",
                    "detail": "positions as broadcast; gaps are shown dotted, never filled in. "
                    + hormuz.windows_phrase(w),
                    "rows": track_rows,
                },
            }
        )
    if len(b["destinations"]) > 1 or len(b["draughts_m"]) > 1:
        out.append(
            {
                "id": f"s{len(out) + 1}",
                "text": f"Its static reports disagree: destination {' and '.join(b['destinations']) or 'not sent'}, "
                f"draught {' and '.join(f'{d:.1f} m' for d in b['draughts_m']) or 'not sent'}. "
                "These are typed in by the crew.",
                "source": {
                    "kind": "static",
                    "label": "AIS static report",
                    "layer": "open",
                    "detail": "self-reported, not measured"
                    + (f". {SYNTHESIZED_NOTE}" if synth else ""),
                    "rows": [
                        [
                            f"report {i + 1}",
                            f"{c['destination'] or 'no destination'}, {c['draught_m'] or '?'} m",
                        ]
                        for i, c in enumerate(b["static_timeline"])
                    ],
                },
            }
        )
    out.append(
        {
            "id": f"s{len(out) + 1}",
            "text": (
                "An AIS name that differs from the OFAC listing is not a violation by itself. "
                if differs
                else "The AIS name matches the OFAC listing. "
            )
            + "Nothing here shows cargo, ownership, where it loaded or who it met.",
            "source": {
                "kind": "note",
                "label": "Limits",
                "layer": "open",
                "detail": "what the evidence does not show",
            },
        }
    )
    return out


def _identity_lead(f: dict, record: bool) -> dict:
    ev, li = f["evidence"], f["listing"]
    b = ev["broadcast"]
    report = HORMUZ / "reports" / f"{f['case_id']}.json"
    rep = json.loads(report.read_text()) if report.is_file() else None
    return {
        "id": f["case_id"],
        "kind": "identity",
        "imo": f["imo"],
        "record": record,
        "synthetic": bool(ev.get("area", {}).get("synthetic")),
        "t0": None if record else ev["track"]["first"] and ev["track"]["first"][0],
        "title": _identity_title(f),
        "comparison": _comparison(f),
        "listing": {
            "name": li["name"],
            "program": li["program"],
            "vessel_type": li.get("vessel_type"),
            "flag": li.get("flag"),
            "source": li["source"],
            "retrieved_at": li["retrieved_at"][:10],
        },
        "ships": {
            "A": {
                "label": f"{_ais_name(b)} (listed as {li['name']})",
                "listed": True,
                "listed_name": li["name"],
                "broadcast_name": _ais_name(b),
                "mmsi": b["mmsi"],
                "imo": f["imo"],
                "flag": b["mmsi_country"],
                "mmsi_country": b["mmsi_country"],
                "ship_type": li["vessel_type"],
                "length_m": b["length_m"],
                "speed_kn_median": ev["track"]["speed_kn_median"],
                "nav_status": next(iter(ev["track"]["nav_status"]), None),
            }
        },
        # Regenerated from the facts on every request, so packs built before a
        # wording fix are served with the corrected notes.
        "contrary": hormuz.contrary(f),
        "author": "ai" if rep else "template",
        "sentences": rep["sentences"] if rep else _identity_sentences(f),
        "checker_cuts": rep.get("checker_cuts", []) if rep else [],
        "review_mode": "shared",
        "decision": _last_decision(f["case_id"]),
    }


def _watch() -> dict:
    p = HORMUZ / "watch.json"
    if not p.is_file():
        raise HTTPException(503, MISSING_DATA)
    return json.loads(p.read_text())


def _spread_minutes(ts: list[str]) -> int | None:
    ts = [t for t in ts if t]
    if len(ts) < 2:
        return None
    d = [datetime.fromisoformat(t) for t in ts]
    return round((max(d) - min(d)).total_seconds() / 60)


def _hormuz_opening(
    record: bool, case_id: str, *, allowed: set[str] | None = None
) -> dict[str, Any]:
    watch = _watch()
    fleet = watch["fleet"]
    if allowed is not None:
        # Filter before deriving membership, timing notes or masking positions.
        fleet = [s for s in fleet if f"h{s['imo']}" in allowed]
        if group := watch.get("cluster"):
            watch["cluster"] = hormuz.summarize_cluster(
                group["day"], [m for m in group["members"] if f"h{m['imo']}" in allowed]
            )
    try:
        f = _pack(case_id)
    except HTTPException:
        raise HTTPException(503, MISSING_DATA) from None
    ev, li = f["evidence"], f["listing"]
    b, pts = ev["broadcast"], ev["track"]["points"]
    if not pts:
        raise HTTPException(503, f"Opening case {case_id} has no positions to replay.")
    t0 = datetime.fromisoformat(pts[0][2])
    points = [[lon, lat, _rel(t, t0)] for lon, lat, t in pts]
    cluster = watch.get("cluster")
    cluster_imos = {m["imo"] for m in cluster["members"]} if cluster else set()
    runs = watch["area"]["window"]["runs"]
    spread = _spread_minutes([m.get("t") for m in cluster["members"]]) if cluster else None
    cluster_note = (
        "Positions and anchor status are broadcast by the ships. "
        "Being anchored near each other does not show they met or moved cargo."
    )
    if spread is not None:
        cluster_note += (
            f" Their last reports that day were up to {spread} minutes apart, "
            "so this is not a single snapshot."
        )
    return {
        "area": "hormuz",
        "case_id": case_id,
        "synthetic": bool(watch["area"].get("synthetic")),
        "t0": None if record else pts[0][2],
        "identity": {
            "listed_name": li["name"],
            "listed_flag": li["flag"],
            "broadcast_name": _ais_name(b),
            "broadcast_flag": b["mmsi_country"],
            "mmsi_country": b["mmsi_country"],
            "imo": f["imo"],
            "name_differs": ev.get("name_differs", True),
            "comparison": _comparison(f),
            "ofac": {
                "program": li["program"],
                "designated": None,
                "linked_to": li["linked_to"],
                "source": li["source"],
                "retrieved_at": li["retrieved_at"][:10],
                "vessel_type": li.get("vessel_type"),
            },
        }
        | ({} if record else {"listed_mmsi": li["mmsi"], "mmsi": b["mmsi"]}),
        "track": {
            "points": points,
            "gaps": [[p[2], q[2]] for p, q in pairwise(points) if q[2] - p[2] > 30 * 60],
        },
        "silence_s": None,
        "coverage_edge_lon": None,
        "label": "Heard west of the Strait of Hormuz",
        "stats": {
            "hours": watch["area"]["window"]["hours"],
            "recording_hours": watch["area"]["window"]["hours"],
            "recordings": len(runs),
            "recording_runs": [
                {"from": r["start"][:10], "to": r["end"][:10], "hours": r["hours"]} for r in runs
            ],
            "ships_heard": watch["area"]["ships_heard"],
            "listed_heard": len(fleet),
            "listed_name_differs": sum(bool(s["name_differs"]) for s in fleet),
            "listed_landlocked_flag": sum(bool(s["mmsi_landlocked"]) for s in fleet),
            "fixes": ev["track"]["fixes"],
            "heard_hours": ev["track"]["hours"],
            "span_hours": ev["track"]["hours"],
            "span_crosses_break": hormuz.crosses_break(ev["track"], ev["window"]),
            "speed_kn": ev["track"]["speed_kn_median"],
        },
        "fleet": [
            {
                "imo": s["imo"],
                "case_id": f"h{s['imo']}",
                "listed_name": s["listed_name"],
                "broadcast_name": s["broadcast_name"],
                "name_differs": s["name_differs"],
                "focus": s["imo"] == f["imo"],
                "lon": s["last"] and s["last"][2],
                "lat": s["last"] and s["last"][1],
                "broadcast_flag": s["mmsi_country"],
                "broadcast_flag_landlocked": s["mmsi_landlocked"],
                "in_cluster": s["imo"] in cluster_imos,
            }
            for s in fleet
        ],
        "cluster": cluster
        and {
            "label": "At anchor off Sharjah, UAE",
            "day": None if record else cluster["day"],
            "ships": cluster["ships"],
            "span_km": cluster["span_km"],
            "center": cluster["center"],
            "report_spread_min": spread,
            "members": [
                {
                    "imo": m["imo"],
                    "case_id": f"h{m['imo']}",
                    "t": None if record else m.get("t"),
                }
                | {
                    k: m[k]
                    for k in (
                        "listed_name",
                        "broadcast_name",
                        "name_differs",
                        "lon",
                        "lat",
                        "nav_status",
                        "destinations",
                    )
                }
                for m in cluster["members"]
            ],
            "note": cluster_note,
        },
        "traffic": watch["traffic"],
    }


def data_problems() -> list[str]:
    """Startup check: what the demo needs that is missing from this checkout."""
    problems = []
    if not (HORMUZ / "watch.json").is_file():
        problems.append(MISSING_DATA)
        return problems
    case = _demo().get("hormuz_case", DEFAULT_HORMUZ_CASE)
    if not (HORMUZ / "packs" / case / "facts.json").is_file():
        problems.append(f"Opening case pack {case} is missing under outputs/cases/hormuz/packs.")
    return problems


@router.get("/opening")
async def opening(record: int = 0, area: str | None = None) -> dict[str, Any]:
    """The opening ship. Hormuz: a listed tanker broadcasting another name.

    Singapore: EXONAVE, listed under another name and flag, sailing out of feed coverage.
    """
    demo = _demo()
    if (area or demo.get("opening", "singapore")) == "hormuz":
        return _hormuz_opening(bool(record), demo.get("hormuz_case", DEFAULT_HORMUZ_CASE))
    pool = await db.init_pool()
    start, end = (datetime.fromisoformat(x) for x in OPENING["window"])
    last_in = await pool.fetchrow(
        "SELECT ts FROM ais_positions WHERE mmsi=$1 AND ts < '2026-09-22' ORDER BY ts DESC LIMIT 1",
        OPENING["mmsi"],
    )
    back = await pool.fetchrow(
        "SELECT ts FROM ais_positions WHERE mmsi=$1 AND ts > '2026-09-22' ORDER BY ts LIMIT 1",
        OPENING["mmsi"],
    )
    t0 = last_in["ts"] if last_in else start.replace(tzinfo=UTC)
    tr = await _track(pool, OPENING["mmsi"], start, end, t0)
    return {
        "identity": {
            k: OPENING[k]
            for k in (
                "listed_name",
                "listed_flag",
                "broadcast_name",
                "broadcast_flag",
                "imo",
                "ofac",
            )
        }
        | ({} if record else {"listed_mmsi": OPENING["listed_mmsi"], "mmsi": OPENING["mmsi"]}),
        "track": tr,
        "area": "singapore",
        "t0": None if record else t0.isoformat(),
        "silence_s": _rel(back["ts"], t0) if back else None,
        "coverage_edge_lon": COVERAGE_EDGE_LON,
        "label": "Left feed coverage",
    }


@router.post("/leads/{case_id}/decision")
async def decide(case_id: str, d: Decision) -> dict[str, Any]:
    _pack(case_id)
    if d.decision not in ("escalate", "dismiss", "needs_evidence", "undo"):
        raise HTTPException(400, "unknown decision")
    DECISIONS.parent.mkdir(parents=True, exist_ok=True)
    with DECISIONS.open("a") as fh:
        fh.write(
            json.dumps(
                {
                    "case": case_id,
                    "decision": d.decision,
                    "note": d.note,
                    "at": datetime.now(UTC).isoformat(),
                }
            )
            + "\n"
        )
    return {"ok": True, "decision": _last_decision(case_id)}
