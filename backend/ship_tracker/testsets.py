"""Draw the evaluation's test sets from the fact packs.

Sets are grouped by ship pair, so the same two ships never appear in two sets.
Demo cases (``--exclude``) are kept out of every set. The sealed set is written
as case ids only, with a SHA-256 of the sorted list so later changes show; its
fact packs are not opened by this script beyond the fields used to stratify.

Default split sizes: 15 development, 40 sealed (about 10 of them
deliberately ordinary or inconclusive) and 12 timed. If there are not enough
cases, thresholds stay as they are and the sets shrink to 10 development and 9
timed before the sealed set is cut.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
from pathlib import Path

SIZES = {"development": 15, "sealed": 40, "timed": 12}
SMALL_SIZES = {"development": 10, "sealed": 40, "timed": 9}
SEALED_ORDINARY = 10
ORDINARY_MAX_BOTH_HEARD = 0.7


def stratum(facts: dict) -> str:
    """'ordinary' (routine-looking or thin evidence) or 'candidate'."""
    ev = facts["evidence"]
    if ev["both_heard_frac"] < ORDINARY_MAX_BOTH_HEARD:
        return "ordinary"
    if ev["flags"]["length_rule"] is False:
        return "ordinary"
    statuses = [next(iter(ev[s]["nav_status_during"]), None) for s in ("ship_A", "ship_B")]
    small = any(
        ev[s]["ship_type"] == "tanker" and (ev[s].get("length_m") or 999) < 120 for s in ("ship_A", "ship_B")
    )
    if small and all(st in ("at anchor", "moored") for st in statuses):
        return "ordinary"
    return "candidate"


def draw(packs: list[dict], exclude: set[str], seed: int) -> dict:
    rng = random.Random(seed)
    groups: dict[tuple, list[dict]] = {}
    for f in packs:
        if f["case_id"] in exclude:
            continue
        ev = f["evidence"]
        key = tuple(sorted((ev["ship_A"]["mmsi"], ev["ship_B"]["mmsi"])))
        groups.setdefault(key, []).append(f)
    keys = sorted(groups)
    rng.shuffle(keys)
    total = sum(len(groups[k]) for k in keys)
    sizes = SIZES if total >= sum(SIZES.values()) else SMALL_SIZES
    # Represent each group by its first case for stratifying.
    ordinary = [k for k in keys if stratum(groups[k][0]) == "ordinary"]
    candidate = [k for k in keys if k not in set(ordinary)]
    sets: dict[str, list[str]] = {name: [] for name in sizes}

    def take(pool: list, name: str, n: int) -> None:
        while pool and len(sets[name]) < n:
            k = pool.pop()
            sets[name].extend(f["case_id"] for f in groups[k])

    take(ordinary, "sealed", SEALED_ORDINARY)
    take(candidate, "sealed", sizes["sealed"])
    rest = ordinary + candidate
    rng.shuffle(rest)
    take(rest, "development", sizes["development"])
    take(rest, "timed", sizes["timed"])
    sealed = sorted(sets["sealed"])
    return {
        "seed": seed,
        "sizes_target": sizes,
        "excluded_demo_cases": sorted(exclude),
        "development": sorted(sets["development"]),
        "timed": sorted(sets["timed"]),
        "sealed": sealed,
        "sealed_sha256": hashlib.sha256("\n".join(sealed).encode()).hexdigest(),
        "short_by": {name: max(0, n - len(sets[name])) for name, n in sizes.items()},
        "unused_cases": sum(len(groups[k]) for k in rest),
    }


def _main() -> None:
    root = Path(__file__).resolve().parents[2]
    ap = argparse.ArgumentParser()
    ap.add_argument("--packs", default=str(root / "outputs/cases/sep/packs"))
    ap.add_argument("--exclude", default="", help="comma-separated demo case ids")
    ap.add_argument("--seed", type=int, default=20261208)
    ap.add_argument("--out", default=str(root / "outputs/cases/sep/testsets.json"))
    a = ap.parse_args()
    packs = [json.loads(p.read_text()) for p in sorted(Path(a.packs).glob("*/facts.json"))]
    result = draw(packs, {x for x in a.exclude.split(",") if x}, a.seed)
    Path(a.out).write_text(json.dumps(result, indent=1))
    print({k: (len(v) if isinstance(v, list) else v) for k, v in result.items() if k != "sealed_sha256"})


if __name__ == "__main__":
    _main()
