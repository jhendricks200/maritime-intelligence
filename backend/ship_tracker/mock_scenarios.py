"""Explicitly synthetic rule exercises. Called only by the mock feeder.

Never run these against a database used for real evidence collection.
Historical fixtures let a local smoke test exercise hour-long rules immediately.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from . import db


@dataclass(frozen=True)
class Scenario:
    mmsi: int
    name: str
    lat: float
    lon: float
    speed: float
    history_minutes: int
    silent_minutes: int = 0
    destination: str = "FUJAIRAH"


SCENARIOS = (
    Scenario(999000001, "MOCK STOPPED TANKER", 26.0, 56.9, 0.1, 210),
    Scenario(999000002, "MOCK SILENT TANKER", 26.01, 56.91, 8.0, 180, 120),
    Scenario(999000003, "MOCK ALONGSIDE A", 26.3, 57.0, 0.1, 65),
    Scenario(999000004, "MOCK ALONGSIDE B", 26.3, 57.002, 0.1, 65),
    Scenario(999000005, "MOCK UNDECLARED DESTINATION", 26.5, 57.5, 8.0, 15, destination="UNKNOWN"),
)


def history_times(scenario: Scenario, now: datetime) -> list[datetime]:
    return [
        now - timedelta(minutes=minutes)
        for minutes in range(scenario.history_minutes, scenario.silent_minutes - 1, -5)
    ]


async def seed_scenarios(now: datetime) -> None:
    for scenario in SCENARIOS:
        times = history_times(scenario, now)
        await db.upsert_vessel(
            mmsi=scenario.mmsi,
            name=scenario.name,
            ship_type="tanker",
            destination=scenario.destination,
            last_seen=times[-1],
        )
        for ts in times:
            await _position(scenario, ts)


async def tick_scenarios(now: datetime) -> None:
    for scenario in SCENARIOS:
        if not scenario.silent_minutes:
            await _position(scenario, now)
            await db.upsert_vessel(mmsi=scenario.mmsi, last_seen=now)


async def _position(scenario: Scenario, ts: datetime) -> None:
    await db.insert_position(
        ts=ts,
        mmsi=scenario.mmsi,
        lat=scenario.lat,
        lon=scenario.lon,
        speed=scenario.speed,
        course=90,
        heading=90,
        nav_status=0,
    )
