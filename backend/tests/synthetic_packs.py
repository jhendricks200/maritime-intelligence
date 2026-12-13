"""A SYNTHETIC encounter fact pack for tests that would otherwise skip on a clean checkout.

Shape follows ``casework`` packs as read by ``leads._masked`` and ``public_copy``.
Names start with SYN and MMSIs use the unallocated 999 prefix. Not evidence.
"""

from __future__ import annotations

import json
from pathlib import Path


def encounter_pack(case_id: str = "c-syn-1") -> dict:
    def ship(name, mmsi, imo, flag):
        return {
            "name": name,
            "mmsi": mmsi,
            "imo": imo,
            "flag": flag,
            "ship_type": "tanker",
            "length_m": 244,
            "speed_kn_median_during": 0.3,
            "nav_status_during": ["at anchor"],
            "static_changes_48h": [
                {
                    "field": "draught",
                    "old": "9.1",
                    "new": "12.4",
                    "ts": "2026-09-20T13:10:00+00:00",
                },
                {
                    "field": "destination",
                    "old": "SYN PORT A",
                    "new": "SYN PORT B",
                    "ts": "2026-09-20T13:20:00+00:00",
                },
            ],
        }

    return {
        "case_id": case_id,
        "kind": "encounter",
        "status": {
            "ship_A_listed": {"listed_name": "SYN LISTED"},
            "ship_B_listed": None,
        },
        "evidence": {
            "window": {
                "start": "2026-09-20T10:00:00+00:00",
                "end": "2026-09-20T16:00:00+00:00",
                "duration_h": 6.0,
            },
            "ship_A": ship("SYN ALPHA", 999000101, 1000307, "Synthetic A"),
            "ship_B": ship("SYN UNLISTED", 999000202, 1000319, "Synthetic B"),
            "antenna_distance_m": {"min": 60, "median": 85, "sd": 12, "max": 140},
            "bins_both_heard": 30,
            "both_heard_frac": 0.83,
            "flags": {"near_coverage_edge": False, "length_rule": True},
            "location": {"lon": 104.0, "lat": 1.3},
            "satellite": {"searched": True, "inspected": False, "optical": None, "radar": None},
            "contrary_evidence": ["Routine bunkering is a plausible explanation."],
            "timeline": [
                {"ts": "2026-09-20T10:00:00+00:00", "who": "both", "what": "came within 140 m"},
                {
                    "ts": "2026-09-20T13:20:00+00:00",
                    "who": "B",
                    "what": "destination SYN PORT A to SYN PORT B",
                },
            ],
        },
    }


def write_packs(root: Path) -> Path:
    d = root / "c-syn-1"
    d.mkdir(parents=True, exist_ok=True)
    (d / "facts.json").write_text(json.dumps(encounter_pack()))
    return d / "facts.json"
