"""Timestamped AIS identity bindings and an IMO-keyed current-identity table."""

from __future__ import annotations

SCHEMA = """
CREATE TABLE IF NOT EXISTS ais_identity_observations (
    mmsi bigint NOT NULL, ts timestamptz NOT NULL, imo bigint NOT NULL, name text,
    PRIMARY KEY (mmsi, ts)
);
CREATE INDEX IF NOT EXISTS idx_identity_imo_ts ON ais_identity_observations(imo, ts DESC);
CREATE TABLE IF NOT EXISTS vessel_identities (
    imo bigint PRIMARY KEY, current_mmsi bigint, current_name text,
    identity_ts timestamptz NOT NULL, name_ts timestamptz
);
"""


def valid_imo(value: int | None) -> bool:
    if not isinstance(value, int) or isinstance(value, bool) or not 1000000 <= value <= 9999999:
        return False
    digits = list(map(int, str(value)))
    return sum(d * w for d, w in zip(digits[:6], range(7, 1, -1), strict=True)) % 10 == digits[-1]


async def record_identity(conn, *, mmsi, imo, name, ts):
    if ts is None or not valid_imo(imo):
        return
    await conn.execute(
        """INSERT INTO ais_identity_observations(mmsi,ts,imo,name)
        VALUES ($1,$2,$3,$4) ON CONFLICT (mmsi,ts) DO NOTHING""",
        mmsi,
        ts,
        imo,
        name,
    )
    # Duplicate timestamps can arrive from overlapping receivers. A conflicting
    # record must not change the canonical identity while history retains another IMO.
    recorded_imo = await conn.fetchval(
        "SELECT imo FROM ais_identity_observations WHERE mmsi=$1 AND ts=$2", mmsi, ts
    )
    if recorded_imo != imo:
        return
    if await conn.fetchval(
        "SELECT EXISTS(SELECT 1 FROM ais_identity_observations WHERE mmsi=$1 AND ts>$2)", mmsi, ts
    ):
        return
    # A reused MMSI must not remain the current identifier of its previous hull.
    await conn.execute(
        """UPDATE vessel_identities SET current_mmsi=NULL, current_name=NULL
        WHERE current_mmsi=$1 AND imo<>$2 AND identity_ts<=$3""",
        mmsi,
        imo,
        ts,
    )
    await conn.execute(
        """INSERT INTO vessel_identities(imo,current_mmsi,current_name,identity_ts,name_ts)
        VALUES ($1,$2,$3,$4,CASE WHEN $3::text IS NULL THEN NULL ELSE $4::timestamptz END)
        ON CONFLICT (imo) DO UPDATE SET current_mmsi=EXCLUDED.current_mmsi,
          current_name=CASE WHEN vessel_identities.current_mmsi IS DISTINCT FROM EXCLUDED.current_mmsi
                            THEN EXCLUDED.current_name
                            WHEN vessel_identities.name_ts>EXCLUDED.identity_ts THEN vessel_identities.current_name
                            ELSE COALESCE(EXCLUDED.current_name,vessel_identities.current_name) END,
          identity_ts=EXCLUDED.identity_ts,
          name_ts=CASE WHEN EXCLUDED.current_name IS NOT NULL THEN GREATEST(EXCLUDED.name_ts,vessel_identities.name_ts)
                       ELSE vessel_identities.name_ts END
        WHERE EXCLUDED.identity_ts>=vessel_identities.identity_ts""",
        imo,
        mmsi,
        name,
        ts,
    )


async def observe_name(conn, *, mmsi, name, ts):
    if name is not None and ts is not None:
        await conn.execute(
            """UPDATE vessel_identities SET current_name=$2,name_ts=$3
            WHERE current_mmsi=$1 AND identity_ts<=$3
              AND (name_ts IS NULL OR name_ts<=$3)""",
            mmsi,
            name,
            ts,
        )
