import hashlib
import json
from datetime import UTC, datetime, timedelta

import pytest
from test_gfw_poller import prepare as prepare_poller
from test_rule_sql import connection as connection
from test_rule_sql import fix, vessel

from ship_tracker import evidence, identity

NOW = datetime(2026, 9, 19, tzinfo=UTC)


def payload():
    return {
        "anomaly": {
            "id": 1,
            "type": "loitering",
            "source": "gfw",
            "external_id": "e1",
            "mmsi": 123456789,
            "start_ts": NOW,
            "end_ts": NOW + timedelta(hours=2),
            "detected_at": NOW,
            "updated_at": NOW,
            "lat": 25.5,
            "lon": 56.8,
            "details": {"gfw_vessel": {"name": "<script>bad</script>"}},
        },
        "track_window": {
            "start": NOW - timedelta(hours=48),
            "end": NOW + timedelta(hours=50),
            "point_count": 0,
        },
        "vessel_static_history": [],
        "warnings": ["No local AIS track."],
        "attribution": "Powered by Global Fishing Watch",
    }


def test_bundle_hashes_revisions_and_human_notes(tmp_path):
    p = payload()
    track = {"type": "FeatureCollection", "features": []}
    name, fingerprint = evidence.write_bundle(tmp_path, p, track)
    folder = tmp_path / name
    manifest = json.loads((folder / "manifest.json").read_text())
    for filename, expected in manifest["sha256"].items():
        assert hashlib.sha256((folder / filename).read_bytes()).hexdigest() == expected
    assert evidence.write_bundle(tmp_path, p, track) == (name, fingerprint)
    (folder / "review-notes.md").write_text("Human reporting notes")
    p["anomaly"]["end_ts"] += timedelta(hours=1)
    assert evidence.write_bundle(tmp_path, p, track)[1] != fingerprint
    assert (folder / "review-notes.md").read_text() == "Human reporting notes"
    assert len(list((folder / "revisions").iterdir())) == 2
    assert "&lt;script&gt;" in (folder / "timeline.md").read_text()
    (folder / "timeline.md").write_text("Human edits")
    with pytest.raises(ValueError, match="modified externally"):
        evidence.write_bundle(tmp_path, p, track)
    assert (folder / "timeline.md").read_text() == "Human edits"


def test_interrupted_bundle_write_can_recover(tmp_path, monkeypatch):
    real_write = evidence.atomic_write

    def failing_write(path, data):
        if path.name == "track.geojson" and path.parent.parent == tmp_path:
            raise OSError("simulated interrupted disk write")
        return real_write(path, data)

    monkeypatch.setattr(evidence, "atomic_write", failing_write)
    with pytest.raises(OSError):
        evidence.write_bundle(tmp_path, payload(), {"features": []})
    monkeypatch.setattr(evidence, "atomic_write", real_write)
    name, _ = evidence.write_bundle(tmp_path, payload(), {"features": []})
    assert (tmp_path / name / "manifest.json").exists()


def test_scene_request_preserves_unknowns_and_queues_without_download():
    p = payload()
    request = evidence.scene_request(p)
    assert request["status"] == "queued_for_manual_session"
    assert request["bbox"][2] - request["bbox"][0] == pytest.approx(
        20 / 111.195 / __import__("math").cos(__import__("math").radians(25.5))
    )
    assert "representative point" in request["bbox_purpose"]
    assert request["preferred"]["product"] == "GRD"
    p["anomaly"].update(lat=None, lon=None, start_ts=None, end_ts=None)
    request = evidence.scene_request(p)
    assert request["bbox"] is None and request["time_window"]["start"] is None
    assert request["status"] == "needs_location_or_time"


def test_scene_request_covers_full_provider_movement_extent():
    p = payload()
    p["provider_record"] = {"raw": {"boundingBox": [78.6186, 6.5182, 79.1743, 6.8196]}}
    request = evidence.scene_request(p)
    assert request["bbox"] == pytest.approx([78.5686, 6.4682, 79.2243, 6.8696])
    assert request["bbox_source"] == "provider_event_extent_buffer"
    p["provider_record"]["raw"]["boundingBox"] = [78.6186, 6.8196, 79.1743, 6.5182]
    assert evidence.scene_request(p)["bbox"] == request["bbox"]


@pytest.mark.parametrize(
    "extent", [[0, 100, 2, 101], [170, 0, -170, 1], [0, 1], [0, 1, float("nan"), 2], [0, 1, "2", 3]]
)
def test_invalid_provider_extent_falls_back_to_representative_point(extent):
    p = payload()
    expected = evidence.scene_request(p)["bbox"]
    p["provider_record"] = {"raw": {"boundingBox": extent}}
    assert evidence.scene_request(p)["bbox"] == expected


async def prepare(c):
    pool = await prepare_poller(c)
    await c.execute("""ALTER TABLE anomalies ADD COLUMN detected_at timestamptz DEFAULT NOW();
        CREATE TEMP TABLE vessel_static_history(mmsi bigint,ts timestamptz,field text,old_value text,new_value text);""")
    await c.execute(identity.SCHEMA.replace("CREATE TABLE IF NOT EXISTS", "CREATE TEMP TABLE"))
    await c.execute(evidence.SCHEMA.replace("CREATE TABLE IF NOT EXISTS", "CREATE TEMP TABLE"))
    return pool


async def insert_event(pool, **updates):
    p = {**payload()["anomaly"], **updates}
    await pool.execute(
        """INSERT INTO anomalies(id,mmsi,type,severity,start_ts,end_ts,lat,lon,details,source,external_id,updated_at)
        VALUES($1,$2,$3,'high',$4,$5,$6,$7,$8::jsonb,$9,$10,$11)""",
        p["id"],
        p["mmsi"],
        p["type"],
        p["start_ts"],
        p["end_ts"],
        p["lat"],
        p["lon"],
        json.dumps(p["details"]),
        p["source"],
        p["external_id"],
        p["updated_at"],
    )


async def test_real_sql_partner_and_cross_mmsi_tracks_and_provenance(connection, tmp_path):
    c = connection
    pool = await prepare(c)
    await insert_event(pool, details={"imo": 9180281, "partner_mmsi": 2}, mmsi=1)
    for mmsi, imo in [(1, 9180281), (2, 9353113), (3, 9180281), (4, 9353113)]:
        await vessel(c, mmsi)
        await fix(c, mmsi, NOW)
        await c.execute("UPDATE ais_positions SET imo=$2 WHERE mmsi=$1", mmsi, imo)
    await c.execute("INSERT INTO vessel_static_history VALUES(1,$1,'name','OLD','NEW')", NOW)
    await c.execute(
        "INSERT INTO gfw_events(event_id,raw,scopes) VALUES('e1','{\"id\":\"e1\"}',ARRAY['imo:9180281'])"
    )
    name = await evidence.export_one(pool, 1, tmp_path)
    saved = json.loads((tmp_path / name / "event.json").read_text())
    track = json.loads((tmp_path / name / "track.geojson").read_text())
    assert {p["properties"]["mmsi"] for p in track["features"]} == {1, 2, 3}
    assert saved["provider_record"]["raw"]["id"] == "e1"
    assert saved["vessel_static_history"][0]["new_value"] == "NEW"
    assert saved["review_status"] == "unreviewed"
    assert await pool.fetchval("SELECT track_points FROM evidence_exports") == 3
    await evidence.write_digest(pool, tmp_path)
    assert name + "/timeline.md" in (tmp_path / "DIGEST.md").read_text()


async def test_empty_track_is_honest_and_export_checkpoint_retries(
    connection, tmp_path, monkeypatch
):
    pool = await prepare(connection)
    await insert_event(pool)
    real = evidence.write_bundle

    def failure(*args):
        raise OSError("disk unavailable")

    monkeypatch.setattr(evidence, "write_bundle", failure)
    assert await evidence.export_cycle(pool, tmp_path) == (1, 0)
    assert await pool.fetchval("SELECT source_updated_at FROM evidence_exports") is None
    assert await pool.fetchval("SELECT last_error FROM evidence_exports") == "disk unavailable"
    monkeypatch.setattr(evidence, "write_bundle", real)
    await pool.execute("UPDATE evidence_exports SET retry_after=NOW()")
    assert await evidence.export_cycle(pool, tmp_path) == (1, 1)
    assert await pool.fetchval("SELECT last_error FROM evidence_exports") is None
    name = await pool.fetchval("SELECT folder FROM evidence_exports")
    saved = json.loads((tmp_path / name / "event.json").read_text())
    assert saved["track_window"]["point_count"] == 0
    assert any("not evidence that AIS was switched off" in w for w in saved["warnings"])
    assert "NO LOCAL AIS TRACK" in (tmp_path / "DIGEST.md").read_text()


async def test_final_refresh_runs_after_post_event_window_closes(connection, tmp_path):
    pool = await prepare(connection)
    now = await pool.fetchval("SELECT NOW()")
    await insert_event(pool, start_ts=now - timedelta(hours=60), end_ts=now - timedelta(hours=49))
    await evidence.export_one(pool, 1, tmp_path)
    await pool.execute(
        "UPDATE evidence_exports SET exported_at=NOW()-INTERVAL '2 hours',refresh_until=NOW()-INTERVAL '1 hour'"
    )
    assert await evidence.export_cycle(pool, tmp_path) == (1, 1)
    assert await evidence.export_cycle(pool, tmp_path) == (0, 0)


async def test_gate_skips_promotes_and_override_and_digest(connection, tmp_path, monkeypatch):
    pool = await prepare(connection)
    await insert_event(pool)
    await pool.execute("UPDATE anomalies SET severity='medium'")
    assert await evidence.export_cycle(pool, tmp_path) == (0, 0)
    assert await pool.fetchval("SELECT status FROM evidence_exports") == "skipped"
    await pool.execute(
        "UPDATE anomalies SET details='{" + '"watchlist_matches":[{"imo":9180281}]' + "}'::jsonb"
    )
    assert await evidence.export_cycle(pool, tmp_path) == (1, 1)
    digest = (tmp_path / "DIGEST.md").read_text()
    assert "1 new bundles" in digest and len(digest.splitlines()) < 220
    await evidence.write_digest(pool, tmp_path)
    assert "0 new bundles" in (tmp_path / "DIGEST.md").read_text()
    await pool.execute("UPDATE anomalies SET details='{}'")
    await evidence.export_cycle(pool, tmp_path)
    assert await pool.fetchval("SELECT status FROM evidence_exports") == "skipped"
    monkeypatch.setenv("EVIDENCE_EXPORT_ALL", "1")
    assert await evidence.export_cycle(pool, tmp_path) == (1, 1)


def test_local_scene_request_keeps_tight_box():
    p = payload()
    p["anomaly"]["source"] = "rule"
    assert evidence.scene_request(p)["bbox"] == pytest.approx([56.75, 25.45, 56.85, 25.55])
