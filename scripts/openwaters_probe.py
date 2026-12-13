"""One-day coverage probe of the Open Waters AIS keyless stream over Hormuz.

Runs as its own process, separate from the AISStream collector, and writes
nothing to the database. Every frame is saved raw to gzip JSON-lines files
under data/raw/openwaters/ (one file per hour, total capped), and a small log
goes to outputs/openwaters/probe.log. Stops by itself after --hours.

Usage (from backend/):  .venv/bin/python ../scripts/openwaters_probe.py --hours 24
Summary afterwards:     .venv/bin/python ../scripts/openwaters_probe.py --summary
"""

from __future__ import annotations

import argparse
import asyncio
import gzip
import json
import logging
import random
import time
from collections import defaultdict
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

import websockets

ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = ROOT / "data" / "raw" / "openwaters"
OUT_DIR = ROOT / "outputs" / "openwaters"
URL = "wss://ais.openwaters.io/v1/stream"
# [minLat, minLon, maxLat, maxLon]: Strait of Hormuz plus Gulf of Oman, 30 sq deg.
BBOX = [[22.0, 54.0, 27.0, 60.0]]
USER_AGENT = "ship-tracker-coverage-probe/0.1"
RAW_CAP_BYTES = 2 * 1024**3  # stop writing raw frames past 2 GB

log = logging.getLogger("openwaters_probe")


def _setup_logging() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(OUT_DIR / "probe.log", maxBytes=5_000_000, backupCount=2)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler])


def _raw_bytes() -> int:
    return sum(p.stat().st_size for p in RAW_DIR.glob("*.jsonl.gz"))


async def run(hours: float) -> None:
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + hours * 3600
    backoff = 5.0
    n_events = 0
    while time.monotonic() < deadline:
        try:
            async with websockets.connect(
                URL, user_agent_header=USER_AGENT, ping_interval=20, max_size=2**20
            ) as ws:
                await ws.send(json.dumps({"type": "subscribe", "bbox": BBOX, "snapshot": True}))
                log.info("connected, subscribed %s", BBOX)
                backoff = 5.0
                while time.monotonic() < deadline:
                    remaining = deadline - time.monotonic()
                    frame = await asyncio.wait_for(ws.recv(), timeout=min(remaining, 600))
                    msg = json.loads(frame)
                    if msg.get("type") != "event":
                        log.info("frame %s: %s", msg.get("type"), str(msg)[:500])
                    else:
                        n_events += 1
                        if n_events % 1000 == 0:
                            log.info("%d events so far", n_events)
                    if _raw_bytes() < RAW_CAP_BYTES:
                        hour = datetime.now(UTC).strftime("%Y%m%dT%H")
                        with gzip.open(RAW_DIR / f"{hour}.jsonl.gz", "at") as fh:
                            fh.write(frame if isinstance(frame, str) else frame.decode())
                            fh.write("\n")
        except TimeoutError:
            log.warning("no frame for 10 minutes; reconnecting")
        except Exception as exc:  # network errors, closes, 1008 limits
            log.warning("stream error %r; retrying in %.0fs", exc, backoff)
            await asyncio.sleep(backoff + random.random())
            backoff = min(backoff * 2, 600)
    log.info("done: %d events", n_events)


def summary() -> dict:
    ships: dict[int, dict] = defaultdict(dict)
    sources: dict[str, int] = defaultdict(int)
    first = last = None
    for path in sorted(RAW_DIR.glob("*.jsonl.gz")):
        with gzip.open(path, "rt") as fh:
            for line in fh:
                try:
                    m = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if m.get("type") != "event" or "mmsi" not in m:
                    continue
                s = ships[m["mmsi"]]
                sources[m.get("source") or "?"] += 1
                t = m.get("time")
                first = min(first or t, t)
                last = max(last or t, t)
                s["n"] = s.get("n", 0) + 1
                body = m.get("message") or {}
                if m.get("msg_type") == "ShipStaticData":
                    if body.get("ImoNumber"):
                        s["imo"] = body["ImoNumber"]
                    dim = body.get("Dimension") or {}
                    if dim.get("A") is not None and dim.get("B") is not None:
                        s["length_m"] = dim["A"] + dim["B"]
                    if body.get("Type") is not None:
                        s["type"] = body["Type"]
                    if body.get("Name"):
                        s["name"] = str(body["Name"]).strip()
    return {
        "first": first,
        "last": last,
        "ships": len(ships),
        "with_imo": sum(1 for s in ships.values() if s.get("imo")),
        "with_length": sum(1 for s in ships.values() if s.get("length_m")),
        "tankers": sum(1 for s in ships.values() if 80 <= int(s.get("type") or 0) <= 89),
        "sources": dict(sources),
        "per_ship": {str(k): v for k, v in ships.items()},
    }


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=float, default=24.0)
    ap.add_argument("--summary", action="store_true")
    args = ap.parse_args()
    if args.summary:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        out = summary()
        (OUT_DIR / "summary.json").write_text(json.dumps(out, indent=1))
        print(json.dumps({k: v for k, v in out.items() if k != "per_ship"}, indent=1))
    else:
        _setup_logging()
        asyncio.run(run(args.hours))
