"""Deterministic, source-attributed evidence bundles. No LLM or imagery API calls."""

from __future__ import annotations

import asyncio
import hashlib
import html
import json
import logging
import math
import os
import re
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

from . import health
from .config import settings

logger = logging.getLogger(__name__)
POINT_LIMIT = 50000
HISTORY_LIMIT = 10000
SCHEMA = """
CREATE TABLE IF NOT EXISTS evidence_exports (
    anomaly_id bigint PRIMARY KEY REFERENCES anomalies(id), folder text,
    source_updated_at timestamptz, exported_at timestamptz, refresh_until timestamptz,
    fingerprint text, last_error text, retry_after timestamptz,
    track_points integer, severity text, event_type text, event_start timestamptz
);
ALTER TABLE evidence_exports ADD COLUMN IF NOT EXISTS status text NOT NULL DEFAULT 'pending';
"""


# JSON type guard keeps malformed/null metadata from breaking the queue.
ELIGIBLE = """COALESCE(a.details->>'historical_backfill','false') != 'true' AND
COALESCE(a.details->>'suppression_reason','') = '' AND
($1::boolean OR a.severity='high' OR
 CASE WHEN jsonb_typeof(a.details->'watchlist_matches')='array'
 THEN jsonb_array_length(a.details->'watchlist_matches')>0 ELSE FALSE END)"""


def export_all():
    value = os.getenv("EVIDENCE_EXPORT_ALL", "0")
    if value not in ("0", "1"):
        raise ValueError("EVIDENCE_EXPORT_ALL must be 0 or 1")
    return value == "1"


def json_value(value):
    return json.loads(value) if isinstance(value, str) else value


def stamp(value):
    if value is None:
        return None
    if value.tzinfo is None:
        raise ValueError("Cannot export timezone-free timestamp")
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def encode(value):
    return json.dumps(value, default=stamp, ensure_ascii=False, indent=2, allow_nan=False) + "\n"


def safe_text(value):
    text = html.escape(str(value)).replace("\n", " ").replace("\r", " ")
    return re.sub(r"([\\`*\[\]_])", r"\\\1", text)


def export_root():
    return Path(os.getenv("EVIDENCE_DIR", str(Path(__file__).resolve().parents[2] / "evidence")))


def matching_imos(details):
    values = set()
    if details.get("imo"):
        values.add(int(details["imo"]))
    for match in details.get("watchlist_matches", []):
        for entry in match.get("entries", [match]):
            if entry.get("imo"):
                values.add(int(entry["imo"]))
    return sorted(values)


def event_folder(event):
    day = (event["start_ts"] or event["detected_at"]).astimezone(UTC).strftime("%Y%m%d")
    kind = re.sub(r"[^a-z0-9_]", "_", event["type"].lower())
    subject = event.get("mmsi") or "unidentified"
    return f"{day}_{kind}_{subject}_{event['id']}"


async def collect_bundle(conn, anomaly_id, *, now=None):
    now = now or datetime.now(UTC)
    row = await conn.fetchrow("SELECT * FROM anomalies WHERE id=$1", anomaly_id)
    if row is None:
        raise ValueError("Anomaly no longer exists")
    event = dict(row)
    event["details"] = details = json_value(event.get("details")) or {}
    source_record = None
    if event["source"] == "gfw":
        raw = await conn.fetchrow(
            "SELECT raw,fetched_at,validation_error FROM gfw_events WHERE event_id=$1",
            event["external_id"],
        )
        if raw:
            source_record = {**dict(raw), "raw": json_value(raw["raw"])}
    participant_ids = set()
    partner_ids = set()
    for value in (event.get("mmsi"), details.get("partner_mmsi"), details.get("previous_mmsi")):
        if value is not None:
            participant_ids.add(int(value))
    if details.get("partner_mmsi") is not None:
        partner_ids.add(int(details["partner_mmsi"]))
    # Preserve the second participant of provider-derived encounters as well.
    if source_record:
        partner = (source_record["raw"].get("encounter") or {}).get("vessel") or {}
        value = str(partner.get("ssvid") or "")
        if len(value) == 9 and value.isdigit():
            participant_ids.add(int(value))
            partner_ids.add(int(value))
    imos = matching_imos(details)
    start = event.get("start_ts")
    end = event.get("end_ts") or start
    window_start = start - timedelta(hours=48) if start else None
    window_end = end + timedelta(hours=48) if end else None
    points, history, identities = [], [], []
    if window_start:
        points = [
            dict(r)
            for r in await conn.fetch(
                """
            SELECT ts,mmsi,imo,lat,lon,speed,course,heading,nav_status FROM ais_positions
            WHERE ts BETWEEN $1 AND $2 AND (imo=ANY($3::bigint[])
                OR mmsi=ANY($6::bigint[])
                OR (mmsi=ANY($4::bigint[]) AND (cardinality($3::bigint[])=0 OR imo IS NULL OR imo=ANY($3::bigint[]))))
            ORDER BY ts,mmsi LIMIT $5
        """,
                window_start,
                window_end,
                imos,
                sorted(participant_ids),
                POINT_LIMIT + 1,
                sorted(partner_ids),
            )
        ]
        participant_ids.update(p["mmsi"] for p in points)
        history = [
            dict(r)
            for r in await conn.fetch(
                """
            SELECT mmsi,ts,field,old_value,new_value FROM vessel_static_history
            WHERE mmsi=ANY($1::bigint[]) AND ts BETWEEN $2 AND $3 ORDER BY ts,mmsi LIMIT $4
        """,
                sorted(participant_ids),
                window_start,
                window_end,
                HISTORY_LIMIT + 1,
            )
        ]
        identities = [
            dict(r)
            for r in await conn.fetch(
                """
            SELECT mmsi,ts,imo,name FROM ais_identity_observations
            WHERE (mmsi=ANY($1::bigint[]) OR imo=ANY($2::bigint[])) AND ts BETWEEN $3 AND $4
            ORDER BY ts,mmsi LIMIT $5
        """,
                sorted(participant_ids),
                imos,
                window_start,
                window_end,
                HISTORY_LIMIT + 1,
            )
        ]
    truncated = len(points) > POINT_LIMIT
    history_truncated = len(history) > HISTORY_LIMIT or len(identities) > HISTORY_LIMIT
    points, history, identities = (
        points[:POINT_LIMIT],
        history[:HISTORY_LIMIT],
        identities[:HISTORY_LIMIT],
    )
    vessels = [
        dict(r)
        for r in await conn.fetch(
            "SELECT * FROM vessels WHERE mmsi=ANY($1::bigint[]) ORDER BY mmsi",
            sorted(participant_ids),
        )
    ]
    canonical = [
        dict(r)
        for r in await conn.fetch(
            "SELECT * FROM vessel_identities WHERE imo=ANY($1::bigint[]) ORDER BY imo", imos
        )
    ]
    warnings = [
        "Automated investigative lead. Human verification is required before publication.",
        "AIS gaps can reflect reception or collection outages. Proximity does not establish cargo transfer.",
        "Current vessel rows are export-time context, not proof of identity at the event time.",
        "Local AIS tracks are independently collected observations, not a GFW historical track download.",
    ]
    if not points:
        warnings.append(
            "No local AIS positions are available for the requested window. The empty track is not evidence that AIS was switched off."
        )
    if window_end and window_end > now:
        warnings.append(
            "The requested post-event window is not complete yet; this bundle will be refreshed."
        )
    if truncated or history_truncated:
        warnings.append(
            "Export limits were reached. This bundle is incomplete; retrieve the full database records before publication."
        )
    if any(p["imo"] is None for p in points):
        warnings.append(
            "Some positions have no verified IMO binding and are included by observed MMSI only."
        )
    if not start:
        warnings.append("Event start time is unknown; no track or scene time has been invented.")
    if event["source"] == "gfw" and not source_record:
        warnings.append("The raw GFW record is missing from local storage.")
    payload = {
        "schema_version": 1,
        "review_status": "unreviewed",
        "data_mode": "live",
        "anomaly": event,
        "provider_record": source_record,
        "vessels_at_export": vessels,
        "imo_identities_at_export": canonical,
        "vessel_static_history": history,
        "ais_identity_observations": identities,
        "track_window": {
            "start": window_start,
            "end": window_end,
            "definition": "48 hours before event start through 48 hours after event end",
            "point_count": len(points),
            "truncated": truncated,
            "history_truncated": history_truncated,
            "first_observed": points[0]["ts"] if points else None,
            "last_observed": points[-1]["ts"] if points else None,
        },
        "warnings": warnings,
        "attribution": "Powered by Global Fishing Watch"
        if event["source"] == "gfw"
        else "AISStream observations; locally computed rule",
    }
    # Individual points preserve times and avoid drawing invented tracks across gaps.
    track = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [p["lon"], p["lat"]]},
                "properties": {k: v for k, v in p.items() if k not in ("lat", "lon")},
            }
            for p in points
        ],
        "properties": payload["track_window"],
    }
    return payload, track


def scene_request(payload):
    event = payload["anomaly"]
    lat, lon, start = event.get("lat"), event.get("lon"), event.get("start_ts")
    end = event.get("end_ts") or start
    bbox = None
    bbox_source = "representative_position_buffer"
    if lat is not None and lon is not None and math.isfinite(lat) and math.isfinite(lon):
        # A review search region, not a claimed vessel footprint; longitude wraps explicitly.
        half_lat = 10 / 111.195 if event.get("source") == "gfw" else 0.05
        half_lon = (
            half_lat / max(math.cos(math.radians(lat)), 0.000001)
            if event.get("source") == "gfw"
            else 0.05
        )
        south, north = max(-90, lat - half_lat), min(90, lat + half_lat)
        west, east = lon - half_lon, lon + half_lon
        if west >= -180 and east <= 180:
            bbox = [west, south, east, north]
    # GFW's representative point can be tens of kilometres from the event ends.
    # Prefer the complete reported extent for imagery discovery, when usable.
    raw = (payload.get("provider_record") or {}).get("raw") or {}
    extent = raw.get("boundingBox") if event.get("source") == "gfw" else None
    if (
        isinstance(extent, list)
        and len(extent) == 4
        and all(type(v) in (int, float) and math.isfinite(v) for v in extent)
    ):
        west, latitude_a, east, latitude_b = extent
        south, north = sorted((latitude_a, latitude_b))
        if -180 <= west <= east <= 180 and -90 <= south <= north <= 90:
            bbox = [
                max(-180, west - 0.05),
                max(-90, south - 0.05),
                min(180, east + 0.05),
                min(90, north + 0.05),
            ]
            bbox_source = "provider_event_extent_buffer"
    return {
        "schema_version": 1,
        "status": "queued_for_manual_session" if bbox and start else "needs_location_or_time",
        "anomaly_id": event["id"],
        "bbox": bbox,
        "bbox_order": "west,south,east,north",
        "bbox_source": bbox_source if bbox else None,
        "bbox_purpose": (
            "Provider representative point, not a hull fix: approximate 10 km half-width search box"
            if event.get("source") == "gfw" and bbox_source == "representative_position_buffer"
            else "Imagery search region with 0.05 degree margin; not a vessel footprint or acquisition-time position"
        ),
        "time_window": {
            "start": start - timedelta(hours=24) if start else None,
            "end": end + timedelta(hours=24) if end else None,
        },
        "preferred": {"mission": "Sentinel-1", "product": "GRD"},
        "fallback": {"mission": "Sentinel-2", "product": "L2A"},
        "instructions": "Separate imagery review session: locate genuine scenes, preserve scene IDs/acquisition times and attribution. No scene has been ordered or downloaded.",
        "event_source": event["source"],
        "external_id": event.get("external_id"),
    }


def timeline(payload):
    event = payload["anomaly"]
    details = event["details"]
    vessel = details.get("gfw_vessel") or {}
    label = safe_text(vessel.get("name") or event.get("mmsi") or "Unidentified vessel")
    lines = [
        f"# {label}: {safe_text(event['type'])}",
        "",
        "**Unreviewed investigative lead. Not publication-ready.**",
        "",
        f"Source: {safe_text(event['source'])}. {payload['attribution']}.",
        f"Event ID: {safe_text(event.get('external_id') or event['id'])}.",
        "",
    ]
    imos = matching_imos(details)
    if imos:
        lines += [
            "Watchlist IMO: "
            + ", ".join(map(str, imos))
            + ". Cohort membership is a reporting hypothesis, not proof of cargo or activity.",
            "",
        ]
    entries = []
    for key, text in (
        ("start_ts", "Source-reported event start"),
        ("end_ts", "Source-reported event end"),
        ("detected_at", "First recorded by this watcher"),
    ):
        if event.get(key):
            entries.append((event[key], text))
    for row in payload["vessel_static_history"]:
        entries.append(
            (
                row["ts"],
                f"AIS MMSI {row['mmsi']}: {safe_text(row['field'])} changed from {safe_text(row['old_value'])} to {safe_text(row['new_value'])}",
            )
        )
    for when, text in sorted(entries):
        lines.append(f"- {stamp(when)}: {text}.")
    lines += ["", "## Position and track", ""]
    if event.get("lat") is not None and event.get("lon") is not None:
        lines.append(
            f"Source-reported representative event position: {event['lat']:.5f}, {event['lon']:.5f}. This is not a continuous track."
        )
    else:
        lines.append("Event position is unknown.")
    window = payload["track_window"]
    lines += [
        f"Local AIS positions: {window['point_count']}. Requested window: {stamp(window['start']) or 'unknown'} to {stamp(window['end']) or 'unknown'}.",
        "GeoJSON contains timestamped observed points only; gaps are not interpolated.",
        "",
        "## Review limits",
        "",
    ]
    lines += [f"- {w}" for w in payload["warnings"]]
    lines += [
        "",
        "## Imagery handoff",
        "",
        "`scene_request.json` is a queued search request for a separate imagery review session. No satellite confirmation is attached.",
        "",
        "Verify `manifest.json` hashes before using the files. Generated files may refresh; save editorial notes in a separate file such as `review-notes.md`.",
        "",
    ]
    return "\n".join(lines)


def atomic_write(path, data):
    # Generated files only. os.replace commits one complete file; manifest is committed last.
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".writing-", delete=False) as f:
        name = f.name
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            os.unlink(name)
            raise
    try:
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def write_bundle(root, payload, track):
    folder = root / event_folder(payload["anomaly"])
    folder.mkdir(parents=True, exist_ok=True)
    files = {
        "event.json": encode(payload).encode(),
        "track.geojson": encode(track).encode(),
        "timeline.md": timeline(payload).encode(),
        "scene_request.json": encode(scene_request(payload)).encode(),
    }
    hashes = {name: hashlib.sha256(data).hexdigest() for name, data in files.items()}
    fingerprint = hashlib.sha256(encode(hashes).encode()).hexdigest()
    manifest_path = folder / "manifest.json"
    old = json.loads(manifest_path.read_text()) if manifest_path.exists() else None
    pending_path = folder / "pending.json"
    pending = json.loads(pending_path.read_text()) if pending_path.exists() else None
    if old:
        # Do not overwrite human edits to generated files. Manual notes are never touched.
        for name, expected in old["sha256"].items():
            path = folder / name
            if path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() not in (
                expected,
                (pending or {}).get("sha256", {}).get(name),
            ):
                raise ValueError(
                    f"Generated file was modified externally: {name}; preserving edits"
                )
    else:
        for name in files:
            path = folder / name
            if path.exists() and (
                not pending
                or hashlib.sha256(path.read_bytes()).hexdigest() != pending["sha256"].get(name)
            ):
                raise ValueError(
                    "Existing bundle has no valid manifest; refusing to overwrite unknown files"
                )
    if (
        old
        and old.get("fingerprint") == fingerprint
        and all((folder / name).exists() for name in files)
    ):
        return folder.name, fingerprint
    # Keep immutable revisions so a refreshed lead retains the earlier source snapshot.
    revision = folder / "revisions" / fingerprint
    revision.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        if not (revision / name).exists():
            atomic_write(revision / name, data)
    manifest = {
        "schema_version": 1,
        "anomaly_id": payload["anomaly"]["id"],
        "fingerprint": fingerprint,
        "written_at": stamp(datetime.now(UTC)),
        "sha256": hashes,
        "revision": f"revisions/{fingerprint}",
        "review_status": "unreviewed",
    }
    atomic_write(revision / "manifest.json", encode(manifest).encode())
    atomic_write(pending_path, encode(manifest).encode())
    for name, data in files.items():
        atomic_write(folder / name, data)
    atomic_write(manifest_path, encode(manifest).encode())
    return folder.name, fingerprint


async def export_one(pool, anomaly_id, root):
    async with pool.acquire() as conn, conn.transaction(isolation="repeatable_read", readonly=True):
        payload, track = await collect_bundle(conn, anomaly_id)
    folder, fingerprint = await asyncio.to_thread(write_bundle, root, payload, track)
    event = payload["anomaly"]
    await pool.execute(
        """
        INSERT INTO evidence_exports(anomaly_id,folder,source_updated_at,exported_at,refresh_until,
            fingerprint,track_points,severity,event_type,event_start)
        VALUES($1,$2,$3,NOW(),$4,$5,$6,$7,$8,$9)
        ON CONFLICT(anomaly_id) DO UPDATE SET folder=$2,source_updated_at=$3,exported_at=NOW(),
            refresh_until=$4,fingerprint=$5,track_points=$6,severity=$7,event_type=$8,event_start=$9,
            last_error=NULL,retry_after=NULL,status='exported'
    """,
        anomaly_id,
        folder,
        event["updated_at"],
        payload["track_window"]["end"],
        fingerprint,
        payload["track_window"]["point_count"],
        event["severity"],
        event["type"],
        event["start_ts"],
    )
    await pool.execute(
        "UPDATE evidence_exports SET status='exported' WHERE anomaly_id=$1", anomaly_id
    )
    return folder


async def write_digest(pool, root):
    rows = await pool.fetch(
        f"""SELECT e.*,a.source,a.mmsi,a.external_id FROM evidence_exports e
        JOIN anomalies a ON a.id=e.anomaly_id WHERE e.folder IS NOT NULL
        AND e.status='exported' AND ({ELIGIBLE})
        ORDER BY a.start_ts DESC NULLS LAST,e.anomaly_id DESC""",
        export_all(),
    )
    state_path = root / ".digest-state.json"
    previous = json.loads(state_path.read_text()) if state_path.exists() else {"ids": []}
    seen = set(previous["ids"])
    new = [r for r in rows if r["anomaly_id"] not in seen]
    failures = await pool.fetchval(
        "SELECT count(*) FROM evidence_exports WHERE status='pending' AND last_error IS NOT NULL"
    )
    skipped = await pool.fetchval("SELECT count(*) FROM evidence_exports WHERE status='skipped'")
    historical = await pool.fetchval(
        "SELECT count(*) FROM anomalies WHERE details->>'historical_backfill'='true'"
    )
    lines = [
        "# Maritime evidence review queue",
        "",
        "Unreviewed investigative leads. No automatic publication. Powered by Global Fishing Watch where indicated.",
        "",
        f"Eligible bundles: {len(rows)}. Skipped anomalies: {skipped}. Export errors: {failures}.",
        f"Historical backfill anomalies excluded from exports: {historical}.",
        "",
        "## New since last digest",
        "",
        f"{len(new)} new bundles; showing up to 50.",
        "",
    ]

    imagery = sorted(root.glob("*/imagery/findings.md"))
    if imagery:
        index = lines.index("## New since last digest")
        lines[index:index] = (
            ["## Imagery attached", ""]
            + [
                f"- [{safe_text(path.parents[1].name)}: imagery findings]({path.relative_to(root).as_posix()})"
                for path in imagery[:10]
            ]
            + [""]
        )

    def entry(row):
        points = (
            f"{row['track_points']} local AIS points"
            if row["track_points"]
            else "NO LOCAL AIS TRACK"
        )
        return f"- [{stamp(row['event_start']) or 'Unknown date'} | {safe_text(row['event_type'])} | MMSI {row['mmsi'] or 'unknown'}]({row['folder']}/timeline.md) | {row['severity']} | {points}"

    lines.extend(entry(r) for r in new[:50])
    lines.extend(
        [
            "",
            "## Latest eligible bundles",
            "",
            f"Newest first; showing {min(140, len(rows))} of {len(rows)}.",
            "",
        ]
    )
    lines.extend(entry(r) for r in rows[:140])
    root.mkdir(parents=True, exist_ok=True)
    await asyncio.to_thread(atomic_write, root / "DIGEST.md", ("\n".join(lines) + "\n").encode())
    await asyncio.to_thread(
        atomic_write, state_path, encode({"ids": [r["anomaly_id"] for r in rows]}).encode()
    )


async def export_cycle(pool, root, *, limit=50):
    changed = await pool.execute(
        f"""INSERT INTO evidence_exports(anomaly_id,status)
        SELECT a.id,CASE WHEN ({ELIGIBLE}) THEN 'pending' ELSE 'skipped' END FROM anomalies a
        ON CONFLICT(anomaly_id) DO UPDATE SET status=CASE
        WHEN EXCLUDED.status='skipped' THEN 'skipped'
        WHEN evidence_exports.status='skipped' THEN 'pending' ELSE evidence_exports.status END
        WHERE (EXCLUDED.status='skipped') IS DISTINCT FROM (evidence_exports.status='skipped')""",
        export_all(),
    )
    rows = await pool.fetch(
        f"""
        SELECT a.id FROM anomalies a LEFT JOIN evidence_exports e ON e.anomaly_id=a.id
        WHERE ({ELIGIBLE}) AND (e.retry_after IS NULL OR e.retry_after<=NOW()) AND
          (e.status='pending' OR e.source_updated_at IS NULL OR a.updated_at>e.source_updated_at
           OR (e.refresh_until>e.exported_at AND e.exported_at<NOW()-INTERVAL '1 hour'))
        ORDER BY (a.severity='high') DESC,a.detected_at,a.id LIMIT $2
    """,
        export_all(),
        limit,
    )
    success = 0
    for row in rows:
        try:
            await export_one(pool, row["id"], root)
            success += 1
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            message = str(exc)[:1000]
            await pool.execute(
                """INSERT INTO evidence_exports(anomaly_id,last_error,retry_after)
                VALUES($1,$2,NOW()+INTERVAL '10 minutes') ON CONFLICT(anomaly_id)
                DO UPDATE SET last_error=$2,retry_after=NOW()+INTERVAL '10 minutes'""",
                row["id"],
                message,
            )
            logger.warning("Evidence export %s failed: %s", row["id"], message)
    digest = root / "DIGEST.md"
    if (
        rows
        or changed != "INSERT 0 0"
        or not digest.exists()
        or datetime.fromtimestamp(digest.stat().st_mtime, UTC).date() < datetime.now(UTC).date()
    ):
        await write_digest(pool, root)
    return len(rows), success


async def run_evidence_writer(pool):
    if settings.mock_ais:
        logger.info("Evidence writer disabled in synthetic mode")
        return
    root = export_root()
    logger.info("Evidence writer active: %s", root)
    while True:
        attempted = 0
        await health.wait_until_up()
        try:
            attempted, written = await export_cycle(pool, root)
            if attempted:
                logger.info("Evidence writer: %d/%d bundles exported", written, attempted)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if health.is_connection_error(exc):
                health.mark_down(exc)
                continue
            logger.exception("Evidence export cycle failed")
        await asyncio.sleep(5 if attempted == 50 else 60)
