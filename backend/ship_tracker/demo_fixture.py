"""SYNTHETIC Hormuz fixture for tests and UI checks. Not evidence.

Writes made-up Open Waters-style frames and a made-up OFAC listing copy, then
runs the real ``hormuz.build`` over them, so a clean checkout can exercise the
API and the demo without the private recordings:

    uv run python -m ship_tracker.demo_fixture --out ../outputs-synthetic
    SHIP_TRACKER_OUTPUTS=../outputs-synthetic uv run python -m ship_tracker.public_api

Every vessel name starts with ``SYN``. IMO numbers are in the unassigned
1000000 range (with valid check digits) and MMSIs use the unallocated 999
prefix, so nothing here can be mistaken for a real ship. The output is marked
``synthetic: true`` and the demo labels it on screen.
"""

from __future__ import annotations

import argparse
import gzip
import json
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from . import hormuz

RUN_1 = (datetime(2026, 12, 1, 6, 0, tzinfo=UTC), datetime(2026, 12, 3, 3, 0, tzinfo=UTC))
RUN_2 = (datetime(2026, 12, 3, 22, 0, tzinfo=UTC), datetime(2026, 12, 5, 23, 24, tzinfo=UTC))
SHARJAH = (25.45, 55.25)


def imo_with_check(base6: int) -> int:
    digits = [int(c) for c in f"{base6:06d}"]
    check = sum(d * w for d, w in zip(digits, range(7, 1, -1), strict=True)) % 10
    return base6 * 10 + check


# (listed name, AIS name, role)
SHIPS: list[tuple[str, str, str]] = [
    ("SYN ALDER", "SYN BIRCH", "opening"),
    ("SYN CORAL", "SYN DUNE", "cluster"),
    ("SYN EMBER", "SYN FJORD", "cluster"),
    ("SYN GARNET", "SYN GARNET", "cluster"),
    ("SYN HARBOR", "SYN ISLE", "cluster"),
    ("SYN JUNIPER", "SYN KESTREL", "cluster"),
    ("SYN LAGOON", "SYN LAGOON", "cluster"),
    ("SYN MERIDIAN", "SYN NORTHWIND", "cluster"),
    ("SYN OPAL", "SYN PELICAN", "single"),
    ("SYN QUARTZ", "SYN RAVEN", "underway_at_anchor"),
    ("SYN SABLE", "SYN TIDEWATER EXPLORER", "outlier_speed"),
    ("SYN UMBER", "SYN UMBER", "moving"),
    ("SYN VALE", "SYN VALE", "moving"),
    ("SYN WILLOW", "SYN CEDAR", "moving"),
    ("SYN XENON", "SYN CEDAR", "moving"),
    ("SYN YARROW", "SYN ZEPHYR", "static_conflict"),
]
FLAGS = ["Cameroon", "Panama", "Comoros", "Gambia"]


def _iso(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%S.000000000Z")


def _times(start: datetime, end: datetime, step_min: float, rng: random.Random) -> list[datetime]:
    out, t = [], start
    while t <= end:
        out.append(t)
        t += timedelta(minutes=step_min * rng.uniform(0.8, 1.2))
    return out


def frames(rng: random.Random) -> tuple[list[dict], dict[str, Any], list[int]]:
    events: list[dict] = []
    vessels: dict[str, Any] = {}
    imos: list[int] = []

    def pos(mmsi: int, t: datetime, lat: float, lon: float, sog: float, nav: int) -> None:
        events.append(
            {
                "type": "event",
                "msg_type": "PositionReport",
                "mmsi": mmsi,
                "time": _iso(t),
                "lat": lat,
                "lon": lon,
                "message": {"Sog": round(sog, 1), "NavigationalStatus": nav},
            }
        )

    def static(mmsi, t, imo, name, length, draught, dest, synthesized=False) -> None:
        events.append(
            {
                "type": "event",
                "msg_type": "ShipStaticData",
                "mmsi": mmsi,
                "time": _iso(t),
                "synthesized": synthesized,
                "message": {
                    "ImoNumber": imo,
                    "Name": name,
                    "CallSign": f"SYN{mmsi % 1000:03d}",
                    "Type": 80,
                    "Dimension": {"A": length - 40, "B": 40},
                    "MaximumStaticDraught": draught,
                    "Destination": dest,
                },
            }
        )

    for i, (listed, ais, role) in enumerate(SHIPS):
        imo = imo_with_check(100010 + i)
        mmsi = 999000001 + i
        imos.append(imo)
        length = 180 + (i * 37) % 160
        vessels[str(imo)] = {
            "ent_num": 900000 + i,
            "name": listed,
            "program": "SYNTHETIC-TEST",
            "callsign": f"SYNL{i:02d}",
            "vessel_type": "Crude Oil Tanker" if i % 3 else "Products Tanker",
            "flag": FLAGS[i % len(FLAGS)],
            "mmsi": 999100001 + i,
            "linked_to": "SYNTHETIC HOLDING CO",
            "aka": [],
        }
        synth = role == "static_conflict" or i % 4 == 0
        static(mmsi, RUN_1[0] + timedelta(minutes=5 + i), imo, ais, length, 11.0, "FUJAIRAH", synth)
        if role == "static_conflict":
            static(mmsi, RUN_2[0] + timedelta(hours=2), imo, ais, length, 14.5, "SOHAR", synth)

        if role == "opening":
            ts = _times(RUN_1[0] + timedelta(hours=8), RUN_1[1], 70, rng)[:39]
            ts += _times(RUN_2[0] + timedelta(hours=1), RUN_2[1], 70, rng)[:39]
            for k, t in enumerate(ts):
                pos(mmsi, t, 26.25 - k * 0.002, 56.60 - k * 0.009, rng.uniform(9, 12), 0)
        elif role == "cluster":
            lat0 = SHARJAH[0] + (i - 4) * 0.02
            lon0 = SHARJAH[1] + ((i * 7) % 5 - 2) * 0.025
            ts = _times(RUN_2[0] + timedelta(hours=10), RUN_2[1] - timedelta(minutes=50), 30, rng)
            ts.append(RUN_2[1] - timedelta(minutes=44 - 3 * i))
            for t in ts:
                pos(
                    mmsi,
                    t,
                    lat0 + rng.uniform(-0.001, 0.001),
                    lon0 + rng.uniform(-0.001, 0.001),
                    rng.uniform(0, 0.3),
                    1,
                )
        elif role == "single":
            pos(mmsi, RUN_1[0] + timedelta(hours=20), 26.55, 56.25, 0.2, 1)
        elif role == "underway_at_anchor":
            for k, t in enumerate(_times(RUN_1[0] + timedelta(hours=2), RUN_1[1], 35, rng)):
                pos(mmsi, t, 26.0 + k * 0.004, 56.9 - k * 0.0005, rng.uniform(7.5, 9.5), 1)
        elif role == "outlier_speed":
            ts = _times(RUN_2[0], RUN_2[0] + timedelta(hours=30), 30, rng)
            for k, t in enumerate(ts):
                pos(mmsi, t, 25.9 + k * 0.003, 57.2 + k * 0.006, 64.0 if k == 5 else 10.5, 0)
        else:
            base = 26.4 + (i % 4) * 0.12
            ts = _times(RUN_1[0] + timedelta(hours=i), RUN_1[0] + timedelta(hours=i + 20), 30, rng)
            for k, t in enumerate(ts):
                pos(mmsi, t, base + k * 0.002, 56.0 + (i % 3) * 0.3 + k * 0.01, 12.0, 0)

    # Background traffic keeps the feed alive across both recording windows.
    for j in range(18):
        mmsi = 999500001 + j
        for run in (RUN_1, RUN_2):
            for t in _times(run[0], run[1], 40, rng):
                pos(
                    mmsi,
                    min(t, run[1]),
                    25.0 + rng.uniform(0, 1.8),
                    55.6 + rng.uniform(0, 2.6),
                    rng.uniform(0, 14),
                    0,
                )
    for run in (RUN_1, RUN_2):
        pos(999599999, run[0], 25.5, 56.0, 5.0, 0)
        pos(999599999, run[1], 25.5, 56.0, 5.0, 0)
    events.sort(key=lambda e: e["time"])
    ofac = {
        "source": "https://example.invalid/SYNTHETIC-OFAC-LIST",
        "retrieved_at": "2026-12-06T00:00:00+00:00",
        "synthetic": True,
        "vessels": vessels,
    }
    return events, ofac, imos


def generate(out: Path, seed: int = 7) -> dict[str, Any]:
    rng = random.Random(seed)
    events, ofac, imos = frames(rng)
    raw = out / "raw" / "openwaters"
    raw.mkdir(parents=True, exist_ok=True)
    with gzip.open(raw / "synthetic.jsonl.gz", "wt") as fh:
        for e in events:
            fh.write(json.dumps(e) + "\n")
    hdir = out / "cases" / "hormuz"
    hdir.mkdir(parents=True, exist_ok=True)
    (hdir / "ofac.json").write_text(json.dumps(ofac, indent=1))
    watch, packs = hormuz.build(raw, ofac, set(imos))
    (hdir / "watch.json").write_text(json.dumps(watch, indent=1))
    for p in packs:
        d = hdir / "packs" / p["case_id"]
        d.mkdir(parents=True, exist_ok=True)
        (d / "facts.json").write_text(json.dumps(p, indent=1))
    opening = f"h{imos[0]}"
    (out / "cases" / "demo_cases.json").write_text(
        json.dumps({"opening": "hormuz", "hormuz_case": opening, "synthetic": True}, indent=1)
    )
    (out / "SYNTHETIC_README.txt").write_text(
        "Everything in this folder is synthetic test data made by ship_tracker.demo_fixture.\n"
        "It is not AIS evidence and must never be used for reporting.\n"
    )
    return {"watch": watch, "packs": packs, "opening": opening}


def _main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True, help="folder to write (used as SHIP_TRACKER_OUTPUTS)")
    a = ap.parse_args()
    r = generate(Path(a.out))
    print(f"SYNTHETIC fixture: {len(r['packs'])} cases, opening {r['opening']}, in {a.out}")


if __name__ == "__main__":
    _main()
