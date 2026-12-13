"""Identity cases from the Open Waters probe recordings over Hormuz.

Reads the raw frames the probe saved (``data/raw/openwaters``), the watchlist
and a saved copy of the matching OFAC SDN rows. Writes nothing to the database.

The feed heard each ship about twice an hour, which is too thin for meeting or
silence cases. One static broadcast is enough for an identity case: the ship
sends an IMO number that OFAC lists under another name.

    python -m ship_tracker.hormuz --sdn-rows rows.csv   # refresh the OFAC copy
    python -m ship_tracker.hormuz                        # build watch.json and packs
"""

from __future__ import annotations

import argparse
import csv
import gzip
import io
import json
import math
import os
import re
import statistics
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from .identity import valid_imo

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data" / "raw" / "openwaters"
OUTPUTS = Path(os.environ.get("SHIP_TRACKER_OUTPUTS") or ROOT / "outputs")
OUT = OUTPUTS / "cases" / "hormuz"
SDN_URL = "https://sanctionslistservice.ofac.treas.gov/api/PublicationPreview/exports/SDN.CSV"
SOG_NOT_AVAILABLE = 102.2  # AIS sends 1023 (102.3 kn) when speed is unknown
GAP_S = 30 * 60

# ITU maritime identification digits and call-sign prefixes for the flags seen here.
MID = {
    "268": "San Marino",
    "273": "Russia",
    "306": "the Dutch Caribbean",
    "314": "Barbados",
    "334": "Honduras",
    "350": "Nicaragua",
    "351": "Panama",
    "352": "Panama",
    "353": "Panama",
    "354": "Panama",
    "355": "Panama",
    "356": "Panama",
    "357": "Panama",
    "422": "Iran",
    "511": "Palau",
    "518": "Cook Islands",
    "611": "Botswana",
    "613": "Cameroon",
    "649": "Mali",
    "650": "Mozambique",
    "655": "Malawi",
    "656": "Niger",
    "750": "Guyana",
}
# Countries with no coastline. A seagoing tanker signalling one of these is unusual.
LANDLOCKED = {"Botswana", "Malawi", "Mali", "Niger"}
RUN_BREAK_S = 3 * 3600  # the whole feed silent this long means the probe was off
CLUSTER_KM = 30.0
NAV = {0: "under way using engine", 1: "at anchor", 5: "moored"}


def mmsi_country(mmsi: int | str | None) -> str | None:
    return MID.get(str(mmsi)[:3]) if mmsi else None


def parse_sdn_rows(text: str) -> dict[int, dict[str, Any]]:
    """Vessel rows of OFAC's SDN.CSV, keyed by IMO number."""
    out = {}
    for row in csv.reader(io.StringIO(text)):
        if len(row) < 12 or row[2].strip() != "vessel":
            continue
        remarks = row[11]
        imo = re.search(r"IMO (\d{7})", remarks)
        if not imo:
            continue
        mmsi = re.search(r"MMSI (\d{9})", remarks)
        linked = re.search(r"Linked To: ([^;]+?)\.?$", remarks.strip())
        out[int(imo.group(1))] = {
            "ent_num": int(row[0]),
            "name": row[1].strip(),
            "program": row[3].strip(),
            "callsign": None if row[5].strip() == "-0-" else row[5].strip(),
            "vessel_type": None if row[6].strip() == "-0-" else row[6].strip(),
            "flag": None if row[9].strip() == "-0-" else row[9].strip(),
            "mmsi": int(mmsi.group(1)) if mmsi else None,
            "linked_to": linked.group(1).strip() if linked else None,
        }
    return out


def name_differs(listed: dict[str, Any], broadcast_names: list[str]) -> bool:
    known = {listed["name"].upper(), *(a.upper() for a in listed.get("aka", []))}
    return not any(n.upper() in known for n in broadcast_names if n)


def _watchlist() -> set[int]:
    wl, imos = yaml.safe_load((ROOT / "watchlist.yaml").read_text()), set()

    def walk(x):
        if isinstance(x, dict):
            if "imo" in x and "source_name" in x:
                imos.add(int(x["imo"]))
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)

    walk(wl)
    return imos


def read_frames(raw: Path, listed_imos: set[int]) -> dict[str, Any]:
    static: dict[int, list[dict]] = defaultdict(list)
    pos: dict[int, list[tuple]] = defaultdict(list)
    with_imo, first, last, times = set(), None, None, []
    for p in sorted(raw.glob("*.jsonl.gz")):
        with gzip.open(p, "rt") as fh:
            for line in fh:
                try:
                    f = json.loads(line)
                except ValueError:
                    continue
                if f.get("type") != "event" or not f.get("mmsi"):
                    continue
                m, mmsi, t = f.get("message") or {}, f["mmsi"], f["time"][:19] + "+00:00"
                if f.get("msg_type") == "ShipStaticData":
                    imo = m.get("ImoNumber")
                    if imo:
                        with_imo.add(mmsi)
                    if imo in listed_imos:
                        d = m.get("Dimension") or {}
                        static[imo].append(
                            {
                                "t": t,
                                "mmsi": mmsi,
                                "name": (m.get("Name") or "").strip(),
                                "callsign": (m.get("CallSign") or "").strip(),
                                "ship_type_code": m.get("Type"),
                                "length_m": (d.get("A") or 0) + (d.get("B") or 0) or None,
                                "draught_m": m.get("MaximumStaticDraught") or None,
                                "destination": (m.get("Destination") or "").strip(),
                                "synthesized": bool(f.get("synthesized")),
                            }
                        )
                elif f.get("lat") is not None and f.get("lon") is not None:
                    sog = m.get("Sog")
                    pos[mmsi].append(
                        (
                            t,
                            round(f["lat"], 5),
                            round(f["lon"], 5),
                            None if sog is None or sog >= SOG_NOT_AVAILABLE else sog,
                            m.get("NavigationalStatus"),
                        )
                    )
                    times.append(t)
                    first = t if first is None or t < first else first
                    last = t if last is None or t > last else last
    return {
        "static": static,
        "pos": pos,
        "with_imo": with_imo,
        "first": first,
        "last": last,
        "runs": runs(times),
    }


def runs(times: list[str]) -> list[dict[str, Any]]:
    """Recording runs: stretches with no feed-wide silence longer than RUN_BREAK_S."""
    out: list[dict[str, Any]] = []
    for t in sorted(times):
        if out and (_dt(t) - _dt(out[-1]["end"])).total_seconds() <= RUN_BREAK_S:
            out[-1]["end"] = t
        else:
            out.append({"start": t, "end": t})
    for r in out:
        r["hours"] = round((_dt(r["end"]) - _dt(r["start"])).total_seconds() / 3600, 1)
    return out


def _km(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Distance in km between two (lat, lon) points."""
    la1, lo1, la2, lo2 = map(math.radians, (*a, *b))
    h = (
        math.sin((la2 - la1) / 2) ** 2
        + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    )
    return 2 * 6371 * math.asin(math.sqrt(h))


def cluster(fleet: list[dict], pos: dict[int, list[tuple]], day: str) -> dict[str, Any] | None:
    """The largest group of listed tankers stopped on one day, every pair within CLUSTER_KM.

    A ship counts if it was heard on ``day`` and its median speed that day was under 1 kn.
    Its place is its last position that day.
    """
    stopped = []
    for f in fleet:
        pts = [x for m in f["mmsis"] for x in pos.get(m, []) if x[0].startswith(day)]
        sp = [x[3] for x in pts if x[3] is not None]
        if pts and sp and statistics.median(sp) < 1:
            last = max(pts)
            stopped.append(
                (
                    f,
                    (last[1], last[2]),
                    last[0],
                    sorted({NAV.get(x[4]) for x in pts if x[4] in NAV}),
                )
            )
    best: list = []
    for seed in stopped:
        group = [seed]
        for s in sorted(stopped, key=lambda s: _km(seed[1], s[1])):
            if s is not seed and all(_km(s[1], g[1]) <= CLUSTER_KM for g in group):
                group.append(s)
        if len(group) > len(best):
            best = group
    members = [
        {
            "imo": f["imo"],
            "listed_name": f["listed_name"],
            "broadcast_name": f["broadcast_name"],
            "name_differs": f["name_differs"],
            "lon": p[1],
            "lat": p[0],
            "t": t,
            "nav_status": nav,
            "destinations": f["destinations"],
        }
        for f, p, t, nav in sorted(best, key=lambda s: s[0]["listed_name"])
    ]
    return summarize_cluster(day, members)


def summarize_cluster(day: str, members: list[dict]) -> dict[str, Any] | None:
    """A subset must meet the same size threshold as the original anchorage."""
    if len(members) < 3:
        return None
    points = [(m["lat"], m["lon"]) for m in members]
    return {
        "day": day,
        "ships": len(members),
        "span_km": round(max(_km(a, b) for a in points for b in points), 1),
        "center": [
            round(statistics.mean(m["lon"] for m in members), 4),
            round(statistics.mean(m["lat"] for m in members), 4),
        ],
        "members": members,
    }


def _dt(s: str) -> datetime:
    return datetime.fromisoformat(s)


def build(
    raw: Path, ofac: dict[str, Any], watch_imos: set[int] | None = None
) -> tuple[dict, list[dict]]:
    listed = {int(k): v for k, v in ofac["vessels"].items()}
    fr = read_frames(raw, (_watchlist() if watch_imos is None else watch_imos) & set(listed))
    hours = sum(r["hours"] for r in fr["runs"])
    listed_mmsis, fleet, packs = set(), [], []
    for imo, rows in sorted(fr["static"].items()):
        entry = listed[imo]
        mmsis = sorted({r["mmsi"] for r in rows})
        listed_mmsis.update(mmsis)
        pts = sorted({x for m in mmsis for x in fr["pos"].get(m, [])})
        names = sorted({r["name"] for r in rows if r["name"]})
        differs = name_differs(entry, names)
        speeds = [x[3] for x in pts if x[3] is not None]
        nav = sorted({NAV.get(x[4], f"code {x[4]}") for x in pts if x[4] is not None})
        changes, prev = [], None
        for r in rows:
            key = (r["name"], r["callsign"], r["destination"], r["draught_m"])
            if key != prev:
                changes.append(
                    {
                        k: r[k]
                        for k in (
                            "t",
                            "name",
                            "callsign",
                            "destination",
                            "draught_m",
                            "synthesized",
                        )
                    }
                )
                prev = key
        broadcast = {
            "name": names[0] if len(names) == 1 else names,
            "mmsi": mmsis[0] if len(mmsis) == 1 else mmsis,
            "mmsi_country": mmsi_country(mmsis[0]),
            "callsign": next((r["callsign"] for r in rows if r["callsign"]), None),
            "length_m": next((r["length_m"] for r in rows if r["length_m"]), None),
            "ship_type_code": rows[0]["ship_type_code"],
            "destinations": sorted({r["destination"] for r in rows if r["destination"]}),
            "draughts_m": sorted({r["draught_m"] for r in rows if r["draught_m"]}),
            "static_reports": len(rows),
            "static_timeline": changes,
        }
        track = {
            "fixes": len(pts),
            "first": pts[0][:3] if pts else None,
            "last": pts[-1][:3] if pts else None,
            "hours": round((_dt(pts[-1][0]) - _dt(pts[0][0])).total_seconds() / 3600, 1)
            if pts
            else 0,
            "speed_kn_median": round(statistics.median(speeds), 1) if speeds else None,
            "speed_kn_max": max(speeds) if speeds else None,
            "nav_status": nav,
            "points": [[x[2], x[1], x[0]] for x in pts],
        }
        fleet.append(
            {
                "imo": imo,
                "listed_name": entry["name"],
                "broadcast_name": names[0] if names else None,
                "name_differs": differs,
                "listed_flag": entry["flag"],
                "mmsi_country": broadcast["mmsi_country"],
                "mmsi_landlocked": broadcast["mmsi_country"] in LANDLOCKED,
                "mmsis": mmsis,
                "destinations": broadcast["destinations"],
                "first_heard": pts[0][0] if pts else rows[0]["t"],
                "fixes": len(pts),
                "last": pts[-1][:3] if pts else None,
            }
        )
        packs.append(
            {
                "case_id": f"h{imo}",
                "kind": "identity",
                "imo": imo,
                "imo_checksum_valid": valid_imo(imo),
                "evidence": {
                    "window": {
                        "start": fr["first"],
                        "end": fr["last"],
                        "hours": round(hours, 1),
                        "runs": fr["runs"],
                    },
                    "broadcast": broadcast,
                    "track": track,
                    "name_differs": differs,
                },
                "listing": entry
                | {
                    "authority": "OFAC",
                    "source": ofac["source"],
                    "retrieved_at": ofac["retrieved_at"],
                },
            }
        )
    others = [m for m in fr["pos"] if m not in listed_mmsis]
    all_ships = set(fr["pos"]) | fr["with_imo"]
    per_ship = [len(v) / hours for v in fr["pos"].values()]
    area = {
        "window": {
            "start": fr["first"],
            "end": fr["last"],
            "hours": round(hours, 1),
            "runs": fr["runs"],
        },
        "ships_heard": len(all_ships),
        "ships_with_imo": len(fr["with_imo"]),
        "listed_heard": len(fleet),
        "listed_name_differs": sum(f["name_differs"] for f in fleet),
        "listed_landlocked_flag": sum(f["mmsi_landlocked"] for f in fleet),
        "fixes_per_ship_hour_mean": round(statistics.mean(per_ship), 2) if per_ship else 0,
        "feed": "SYNTHETIC test fixture, not real AIS"
        if ofac.get("synthetic")
        else "Open Waters AIS (keyless public stream, mostly via AISHub)",
        "synthetic": bool(ofac.get("synthetic")),
    }
    for p in packs:
        p["evidence"]["area"] = area
        p["evidence"]["contrary_evidence"] = contrary(p)
    watch = {
        "area": area,
        "cluster": cluster(fleet, fr["pos"], fr["last"][:10]),
        "fleet": fleet,
        "traffic": [[fr["pos"][m][-1][2], fr["pos"][m][-1][1]] for m in others],
    }
    return watch, packs


_COUNT_WORDS = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six"}


def windows_phrase(window: dict) -> str:
    """'The two recording windows total 94.4 hours.' from a pack's evidence window."""
    n = len(window.get("runs") or []) or 1
    word = _COUNT_WORDS.get(n, str(n))
    noun = "window totals" if n == 1 else "windows total"
    return f"The {word} recording {noun} {window['hours']:.1f} hours."


def coverage_note(tr: dict, window: dict) -> str:
    """How much of the ship the feed saw.

    The span between the first and last fix is elapsed time, not time heard, and
    can be longer than the recording windows when it crosses a break between
    them. It is reported as measured and never clamped.
    """
    n = tr["fixes"]
    if n == 0:
        return "The feed sent static reports for this ship but no positions. " + windows_phrase(
            window
        )
    if n == 1:
        return "The feed heard one position from this ship. " + windows_phrase(window)
    note = (
        f"{n} positions spanning {tr['hours']:.1f} hours from first to last fix. "
        + windows_phrase(window)
        + " Between fixes the ship is not seen."
    )
    if crosses_break(tr, window):
        note += " The span includes a break between recording windows when nothing was recorded."
    return note


def crosses_break(tr: dict, window: dict) -> bool:
    pts = tr.get("points") or []
    rs = window.get("runs") or []
    if len(pts) < 2 or len(rs) < 2:
        return False

    def run_of(t: str) -> int | None:
        return next((i for i, r in enumerate(rs) if r["start"] <= t <= r["end"]), None)

    return run_of(pts[0][2]) != run_of(pts[-1][2])


def broadcast_names(b: dict) -> list[str]:
    n = b.get("name")
    return [x for x in (n if isinstance(n, list) else [n]) if x]


def contrary(p: dict) -> list[str]:
    ev = p["evidence"]
    b, tr = ev["broadcast"], ev["track"]
    differs = ev.get("name_differs", True)
    notes = [
        "Ships are renamed and reflagged when they are sold. An AIS name that differs from the "
        "OFAC listing is not a violation by itself, and does not show when any change happened."
        if differs
        else "The AIS name matches the OFAC listing. This case rests on the listed IMO number "
        "being heard here, not on a name difference.",
        "Name, call sign, destination and draught are typed in by the crew. Nothing here checks them.",
        f"The MMSI country code points to {b['mmsi_country']}, but no registry was checked, "
        "so the flag is unconfirmed."
        if b["mmsi_country"]
        else "No registry was checked, so the flag is unconfirmed.",
        "Nothing here shows cargo, where the ship loaded, who owns it now or who it met.",
        coverage_note(tr, ev["window"]),
        "GPS interference is common in this area, so single positions can be wrong.",
    ]
    if any(c["synthesized"] for c in b["static_timeline"]):
        notes.append(
            "The feed marks these static reports as synthesized, so their order may not be reliable."
        )
    return notes


def _main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", default=str(RAW))
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--sdn-rows", help="CSV rows from OFAC's SDN.CSV to save as the listing copy")
    ap.add_argument("--alt-rows", help="CSV rows from OFAC's ALT.CSV (alternate names)")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    ofac_path = out / "ofac.json"
    if a.sdn_rows:
        vessels = parse_sdn_rows(Path(a.sdn_rows).read_text())
        by_ent = {v["ent_num"]: v for v in vessels.values()}
        for v in vessels.values():
            v["aka"] = []
        if a.alt_rows:
            for row in csv.reader(io.StringIO(Path(a.alt_rows).read_text())):
                if len(row) >= 4 and row[0].isdigit() and int(row[0]) in by_ent:
                    by_ent[int(row[0])]["aka"].append(row[3].strip())
        ofac_path.write_text(
            json.dumps(
                {
                    "source": SDN_URL,
                    "retrieved_at": datetime.now(UTC).isoformat(timespec="seconds"),
                    "vessels": vessels,
                },
                indent=1,
            )
        )
        print(len(vessels), "OFAC vessel rows saved")
    watch, packs = build(Path(a.raw), json.loads(ofac_path.read_text()))
    (out / "watch.json").write_text(json.dumps(watch, indent=1))
    for p in packs:
        d = out / "packs" / p["case_id"]
        d.mkdir(parents=True, exist_ok=True)
        (d / "facts.json").write_text(json.dumps(p, indent=1))
    print(json.dumps(watch["area"], indent=1))
    print(json.dumps(watch["cluster"], indent=1))
    for f in watch["fleet"]:
        print(
            f["imo"],
            f["listed_name"],
            "->",
            f["broadcast_name"],
            "differs" if f["name_differs"] else "same",
            f["fixes"],
            "fixes",
        )


if __name__ == "__main__":
    _main()
