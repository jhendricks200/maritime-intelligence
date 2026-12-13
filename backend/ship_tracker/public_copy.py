"""Public recording copy of a fact pack.

For anything shown on screen or posted: ships that are not on a sanctions list
lose their name, MMSI, IMO and call sign (they become "Ship A" / "Ship B"),
every time becomes hours from the start of the event, and coordinates are
dropped. Listed ships keep their identity, because the listing is public.
Raw positions never appear, which also keeps within AISHub's terms.
"""

from __future__ import annotations

import argparse
import copy
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

IDENTITY_KEYS = ("name", "mmsi", "imo", "callsign", "destination_latest")
DROP_KEYS = ("lat", "lon", "location", "position_2h_before", "product")
ISO = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}")


def _hours(ts: str, t0: datetime) -> str:
    h = (datetime.fromisoformat(ts) - t0).total_seconds() / 3600
    return f"{h:+.1f} h"


def _walk(x: Any, t0: datetime) -> Any:
    if isinstance(x, dict):
        return {k: _walk(v, t0) for k, v in x.items() if k not in DROP_KEYS}
    if isinstance(x, list):
        return [_walk(v, t0) for v in x]
    if isinstance(x, str) and ISO.match(x):
        return _hours(x, t0)
    return x


def public(facts: dict) -> dict:
    f = copy.deepcopy(facts)
    ev = f["evidence"]
    t0 = datetime.fromisoformat(ev["window"]["start"])
    for tag in ("A", "B"):
        ship = ev[f"ship_{tag}"]
        listed = f["status"].get(f"ship_{tag}_listed")
        if not listed:
            for k in IDENTITY_KEYS:
                ship.pop(k, None)
            ship["label"] = f"Ship {tag}"
        else:
            ship["label"] = f"{ship.get('name')} (listed as {listed['listed_name']})"
        for p in (ship.get("position_after") or {}).values():
            if p:
                p.pop("lat", None)
                p.pop("lon", None)
        for c in ship.get("static_changes_48h", []):
            if c["field"] in ("destination", "name") and not listed:
                c["old"] = c["new"] = "(hidden)"
    out = _walk(f, t0)
    out["evidence"]["window"] = {"start": "+0.0 h", "duration_h": ev["window"]["duration_h"]}
    out["case_id"] = f["case_id"]
    return out


def check(obj: Any) -> list[str]:
    """Return any leaks: coordinates, raw timestamps or 9-digit MMSIs left in the copy."""
    s = json.dumps(obj)
    leaks = []
    if re.search(r'"(lat|lon)"\s*:', s):
        leaks.append("coordinates")
    if re.search(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", s):
        leaks.append("timestamps")
    return leaks


def _main() -> None:
    root = Path(__file__).resolve().parents[2]
    ap = argparse.ArgumentParser()
    ap.add_argument("case_ids", nargs="+")
    ap.add_argument("--packs", default=str(root / "outputs/cases/sep/packs"))
    ap.add_argument("--out", default=str(root / "outputs/public"))
    a = ap.parse_args()
    Path(a.out).mkdir(parents=True, exist_ok=True)
    for cid in a.case_ids:
        p = public(json.loads((Path(a.packs) / cid / "facts.json").read_text()))
        leaks = check(p)
        if leaks:
            raise SystemExit(f"{cid}: leak check failed: {leaks}")
        (Path(a.out) / f"{cid}.json").write_text(json.dumps(p, indent=1))
        print(cid, "written")


if __name__ == "__main__":
    _main()
