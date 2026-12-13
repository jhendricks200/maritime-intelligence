"""Background coroutine: runs anomaly rules over every hotspot box each minute."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta

import asyncpg

from .. import db, health
from ..config import BOXES
from .ais_gap import check_ais_gap
from .loitering import check_loitering
from .reappearance import check_reappearance
from .sts_proximity import check_sts_proximity

logger = logging.getLogger(__name__)

RUNNER_INTERVAL = 60  # seconds between cycles
WINDOW_HOURS = 3  # how much recent track each rule looks at

# How close a new hit's start must be to an existing row's end to be treated
# as the same continuing event rather than a new one.
MERGE_WINDOWS = {
    "loitering": timedelta(minutes=15),
    "sts_proximity": timedelta(minutes=10),
    "ais_gap": timedelta(hours=24),
    "destination_mismatch": timedelta(minutes=15),
}


async def run_anomaly_runner(pool: asyncpg.Pool) -> None:
    logger.info("Anomaly runner started (%d box(es))", len(BOXES))
    while True:
        await health.wait_until_up()
        try:
            await _run_cycle(pool)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if health.is_connection_error(exc):
                health.mark_down(exc)
                continue
            logger.exception("Anomaly runner cycle failed")
        await asyncio.sleep(RUNNER_INTERVAL)


async def _run_cycle(pool: asyncpg.Pool) -> None:
    now = datetime.now(tz=UTC)
    created = updated = 0
    candidates = await check_reappearance(pool, now - timedelta(hours=3))
    for box_name in ("fujairah_opl", "malaysia_eopl"):
        if box_name not in BOXES:
            continue
        bbox = BOXES[box_name]
        checks = (
            (check_loitering, now - timedelta(hours=26), {"min_hours": 24, "tankers_only": True}),
            (
                check_ais_gap,
                now - timedelta(hours=3),
                {"gap_minutes": 720, "tankers_only": True, "lookback_hours": 180 * 24},
            ),
            (
                check_sts_proximity,
                now - timedelta(hours=4),
                {
                    "distance_m": 200,
                    "min_duration_min": 180,
                    "tankers_only": True,
                    "exclude_zones": False,
                },
            ),
        )
        for check_fn, since, options in checks:
            try:
                found = await check_fn(pool, bbox, since, **options)
                for c in found:
                    c.setdefault("details", {})["box"] = box_name
                    c["details"]["policy"] = "tanker_behavior_v1"
                candidates.extend(found)
            except Exception:
                logger.exception("Anomaly check %s failed for box %s", check_fn.__name__, box_name)
    for candidate in candidates:
        _, is_new = await db.upsert_anomaly(
            pool, merge_window=MERGE_WINDOWS.get(candidate["type"], timedelta(0)), **candidate
        )
        created += int(is_new)
        updated += int(not is_new)
    if created or updated:
        logger.info("Anomaly runner: %d new, %d extended", created, updated)
