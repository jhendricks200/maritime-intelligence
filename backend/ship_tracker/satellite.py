"""Nearest Sentinel scene for a case, from a saved Copernicus catalogue search.

Catalogue metadata only: nothing is downloaded and no image is inspected.
Cloud cover is the tile-wide figure, not the cloud at the ship's position.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

CLOUD_NOTE = "Cloud cover is for the whole 100 km tile, not the ship's position."


def _ring(footprint: str) -> list[tuple[float, float]]:
    m = re.search(r"\(\(+([^()]+)\)", footprint)
    if not m:
        return []
    pts = []
    for pair in m.group(1).split(","):
        lon, lat = pair.split()[:2]
        pts.append((float(lon), float(lat)))
    return pts


def contains(ring: list[tuple[float, float]], lon: float, lat: float) -> bool:
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i]
        xj, yj = ring[j]
        if (yi > lat) != (yj > lat) and lon < (xj - xi) * (lat - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def load_scenes(paths: list[Path]) -> list[dict[str, Any]]:
    scenes, seen = [], set()
    for p in paths:
        for v in json.loads(p.read_text()).get("value", []):
            name = v["Name"]
            if "_COG" in name:  # same acquisition, cloud-optimised copy
                continue
            key = (name.split("_")[0][:2], v["ContentDate"]["Start"], v["Footprint"])
            if key in seen:
                continue
            seen.add(key)
            cloud = next(
                (a["Value"] for a in v.get("Attributes", []) if a["Name"] == "cloudCover"), None
            )
            scenes.append(
                {
                    "product": name,
                    "mission": "S2" if name.startswith("S2") else "S1",
                    "t": v["ContentDate"]["Start"],
                    "cloud_cover_pct": None if cloud is None else round(float(cloud), 1),
                    "ring": _ring(v["Footprint"]),
                }
            )
    return scenes


def _dt(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def nearest(
    scenes: list[dict], lon: float, lat: float, start: str, end: str, mission: str
) -> dict | None:
    s0, s1 = _dt(start), _dt(end)
    best, best_h = None, None
    for sc in scenes:
        if sc["mission"] != mission or not contains(sc["ring"], lon, lat):
            continue
        t = _dt(sc["t"])
        h = (
            0.0
            if s0 <= t <= s1
            else min(abs((t - s0).total_seconds()), abs((t - s1).total_seconds())) / 3600
        )
        if best_h is None or h < best_h:
            best, best_h = sc, h
    if best is None:
        return None
    return {
        "product": best["product"],
        "image_time": best["t"],
        "hours_between_image_and_event": round(best_h, 1),
        "during_event": best_h == 0.0,
        "cloud_cover_pct": best["cloud_cover_pct"],
    }


def for_case(scenes: list[dict], lon: float, lat: float, start: str, end: str) -> dict[str, Any]:
    optical = nearest(scenes, lon, lat, start, end, "S2")
    radar = nearest(scenes, lon, lat, start, end, "S1")
    return {
        "searched": True,
        "inspected": False,
        "source": "Copernicus Data Space catalogue, Sentinel-2 L2A and Sentinel-1 GRD",
        "optical": optical,
        "radar": radar,
        # Kept for older readers of the pack.
        "hours_between_image_and_event": optical and optical["hours_between_image_and_event"],
        "cloud_cover_pct": optical and optical["cloud_cover_pct"],
        "cloud_note": CLOUD_NOTE,
    }


def contrary_note(sat: dict | None) -> str:
    if not sat or not sat.get("searched"):
        return "No satellite image was searched for this case, so nothing visual confirms or contradicts it."
    o = sat.get("optical")
    if not o:
        return "No Sentinel-2 image covers this spot in the search window, so nothing visual confirms or contradicts it."
    when = (
        "during the encounter"
        if o["during_event"]
        else f"{o['hours_between_image_and_event']:.0f} h from the encounter"
    )
    return (
        f"The closest Sentinel-2 image was taken {when}, with {o['cloud_cover_pct']:.0f}% cloud over its tile. "
        "It has not been looked at, so nothing visual confirms or contradicts the case yet."
    )
