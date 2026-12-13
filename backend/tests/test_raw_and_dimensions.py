import gzip
import importlib

from ship_tracker.ingest import _parse_dimension


def test_parse_dimension():
    assert _parse_dimension({"A": 150, "B": 33, "C": 16, "D": 16}) == (150, 33, 16, 16)
    assert _parse_dimension({"A": 0, "B": 0, "C": 0, "D": 0}) is None
    assert _parse_dimension(None) is None
    assert _parse_dimension({"A": "x"}) is None


def test_raw_archive_writes_gzip_lines(tmp_path, monkeypatch):
    monkeypatch.setenv("RAW_ARCHIVE_DIR", str(tmp_path))
    from ship_tracker import raw_archive

    raw_archive = importlib.reload(raw_archive)
    raw_archive.save('{"MessageType":"PositionReport"}', "regional")
    raw_archive.save(b'{"MessageType":"ShipStaticData"}\n', "regional")
    raw_archive.close_all()
    files = list(tmp_path.glob("regional/*/*.jsonl.gz"))
    assert len(files) == 1
    with gzip.open(files[0], "rt") as fh:
        lines = fh.read().splitlines()
    assert len(lines) == 2 and lines[1].endswith('{"MessageType":"ShipStaticData"}')


def test_update_dimensions_against_postgres():
    import asyncio
    import os

    import pytest

    url = os.getenv("TEST_POSTGIS_DATABASE_URL")
    if not url:
        pytest.skip("TEST_POSTGIS_DATABASE_URL not set")

    async def run():
        import asyncpg

        from ship_tracker import db

        conn = await asyncpg.connect(url)
        created = await conn.fetchval("SELECT to_regclass('vessels') IS NULL")
        if created:
            await conn.execute("CREATE TABLE vessels (mmsi BIGINT PRIMARY KEY)")
        try:
            await conn.execute("ALTER TABLE vessels ADD COLUMN IF NOT EXISTS dim_a SMALLINT, ADD COLUMN IF NOT EXISTS dim_b SMALLINT, ADD COLUMN IF NOT EXISTS dim_c SMALLINT, ADD COLUMN IF NOT EXISTS dim_d SMALLINT, ADD COLUMN IF NOT EXISTS length_m SMALLINT, ADD COLUMN IF NOT EXISTS beam_m SMALLINT")
            await conn.execute("INSERT INTO vessels (mmsi) VALUES (999000001) ON CONFLICT DO NOTHING")
            db._pool = await asyncpg.create_pool(url, min_size=1, max_size=1)
            await db.update_dimensions(999000001, 150, 33, 16, 16)
            row = await conn.fetchrow("SELECT length_m, beam_m FROM vessels WHERE mmsi=999000001")
            assert (row["length_m"], row["beam_m"]) == (183, 32)
        finally:
            if created:
                await conn.execute("DROP TABLE vessels")
            else:
                await conn.execute("DELETE FROM vessels WHERE mmsi=999000001")
            await conn.close()
            await db.close_pool()

    asyncio.run(run())
