"""Reproducible descriptive AIS-event statistics, never causal estimates."""

from __future__ import annotations

import csv
import json
from collections import Counter
from datetime import UTC, datetime, timedelta


def time(value):
    if not value:
        return None
    if not isinstance(value, str):
        raise ValueError("invalid event timestamp type")
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        raise ValueError("naive event timestamp")
    return stamp.astimezone(UTC)


def union_hours(intervals, start, end):
    clipped = sorted((max(a, start), min(b, end)) for a, b in intervals if a < end and b > start)
    total = 0.0
    stop = start
    for a, b in clipped:
        a = max(a, stop)
        if b > a:
            total += (b - a).total_seconds() / 3600
            stop = b
    return total


def region(position):
    lat, lon = position.get("lat"), position.get("lon")
    if lat is None or lon is None:
        return "unknown"
    try:
        lat, lon = float(lat), float(lon)
    except (TypeError, ValueError):
        return "unknown"
    if not -90 <= lat <= 90 or not -180 <= lon <= 180:
        return "unknown"
    for name, south, north, west, east in [
        ("Gulf of Oman", 22, 26.3, 56, 61),
        ("Persian Gulf", 24, 31, 47, 56.5),
        ("Sri Lanka", 4, 11, 78, 83),
        ("Malaysia/Singapore", -2, 8, 98, 106),
        ("Red Sea", 12, 30, 32, 44),
        ("China", 18, 42, 108, 125),
        ("Arabian Sea", 0, 26, 44, 78),
    ]:
        if south <= lat <= north and west <= lon <= east:
            return name
    return "other"


def port_country(raw):
    visit = raw.get("port_visit") or {}
    # Only provider country codes qualify; coordinates alone do not assign jurisdiction.
    anchorage = visit.get("intermediateAnchorage") or visit.get("startAnchorage") or {}
    code = anchorage.get("flag") or anchorage.get("country")
    return "Iran" if code in ("IRN", "IR", "Iran") else "elsewhere" if code else "unknown"


def csv_file(path, rows):
    with path.open("w", newline="") as stream:
        if not rows:
            return
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def build_outputs(out, job, cohort, state):
    start, end = time(job["start"]), time(job["as_of"])
    blockade = time(job["blockade_start"])
    pause = time(job["pause_start_assumption"])
    resume = time(job["resumption"])
    periods = {
        "before": (start, blockade),
        "after": (blockade, end),
        "initial_blockade": (blockade, pause),
        "pause": (pause, resume),
        "resumed_blockade": (resume, end),
    }
    weeks = []
    monday = start - timedelta(days=start.weekday())
    while monday < end:
        weeks.append((monday, max(start, monday), min(end, monday + timedelta(days=7))))
        monday += timedelta(days=7)
    owners = {}
    for identity_path in (out / "identities").glob("*.json"):
        for hit in json.loads(identity_path.read_text()):
            if hit.get("id") and hit.get("imo"):
                owners.setdefault(hit["id"], set()).add(hit["imo"])
    ambiguous_ids = {key for key, imos in owners.items() if len(imos) > 1}
    per_week, vessels = [], []
    quality = Counter()
    provider_latest = None
    provider_events = {}
    for vessel in cohort:
        imo = vessel["imo"]
        status = state["vessels"].get(str(imo), {}).get("status", "missing")
        rows = (
            json.loads((out / "events" / f"{imo}.json").read_text()) if status == "complete" else []
        )
        identities_path = out / "identities" / f"{imo}.json"
        identities = json.loads(identities_path.read_text()) if identities_path.exists() else []
        allowed = {h["id"] for h in identities if h.get("imo") == imo and h.get("id")}
        conflicting = {
            h["id"]
            for h in identities
            if h.get("id") in allowed and h.get("imo") not in (imo, None)
        }
        conflicting |= allowed & ambiguous_ids
        allowed -= conflicting
        quality["ambiguous_identity_ids_excluded"] += len(conflicting)
        intervals = {"loitering": [], "gap": []}
        ports, positions, event_ids = [], [], set()
        for raw in rows:
            if raw.get("id"):
                provider_events[raw["id"]] = raw.get("type")
            eid = raw.get("id")
            if not eid or eid in event_ids:
                quality["duplicate_or_missing_ids"] += 1
                continue
            event_ids.add(eid)
            # The primary event vessel, not merely an encounter's other participant.
            if (raw.get("vessel") or {}).get("id") not in allowed:
                quality["unmatched_primary_vessel"] += 1
                continue
            try:
                a, b = time(raw.get("start")), time(raw.get("end"))
            except (ValueError, TypeError):
                quality["invalid_timestamp"] += 1
                continue
            if a is None or (b is not None and b < a):
                quality["invalid_interval"] += 1
                continue
            if b and b <= end:
                provider_latest = max(provider_latest or b, b)
                if raw.get("position"):
                    positions.append((b, region(raw["position"])))
            kind = raw.get("type")
            if kind in intervals:
                if b is None:
                    quality["open_intervals_excluded"] += 1
                else:
                    intervals[kind].append((a, b))
            if kind == "port_visit" and start <= a < end:
                ports.append((a, port_country(raw)))
                quality[
                    "port_confidence_"
                    + str((raw.get("port_visit") or {}).get("confidence", "unknown"))
                ] += 1
        positions.sort()
        if status == "complete" and not allowed:
            status = "identity_ambiguous"
        complete = status == "complete"
        latest_identity = max(
            (h for h in identities if h.get("id") in allowed and h.get("imo") == imo),
            key=lambda h: h.get("last_seen") or "",
            default={},
        )
        record = {
            "imo": imo,
            "name": vessel["source_name"],
            "name_basis": "Official source-listed name",
            "latest_gfw_name": latest_identity.get("name"),
            "latest_gfw_mmsi": latest_identity.get("mmsi"),
            "latest_gfw_identity_seen": latest_identity.get("last_seen"),
            "gfw_vessel_ids": ";".join(sorted(allowed)),
            "status": status,
            "event_count": len(event_ids),
            "ambiguous_identity_ids": len(conflicting),
        }
        for name, (a, b) in periods.items():
            days = (b - a).total_seconds() / 86400
            for kind in intervals:
                hours = union_hours(intervals[kind], a, b) if complete else None
                record[f"{name}_{kind}_hours"] = round(hours, 3) if hours is not None else None
                record[f"{name}_{kind}_hours_per_calendar_day"] = (
                    round(hours / days, 6) if hours is not None else None
                )
            record[f"{name}_calendar_days"] = round(days, 6)
            record[f"{name}_port_visits"] = (
                sum(a <= stamp < b for stamp, _ in ports) if complete else None
            )
        for name, (a, b) in periods.items():
            for country in ("Iran", "elsewhere", "unknown"):
                record[f"{name}_port_visits_{country.lower()}"] = (
                    sum(a <= stamp < b and location == country for stamp, location in ports)
                    if complete
                    else None
                )
        record["loitering_rate_change_after_minus_before"] = (
            record["after_loitering_hours_per_calendar_day"]
            - record["before_loitering_hours_per_calendar_day"]
            if complete
            else None
        )
        vessels.append(record)
        for week, a, b in weeks:
            last = [p for p in positions if p[0] < b]
            per_week.append(
                {
                    "iso_week": week.strftime("%G-W%V"),
                    "week_start": week.date().isoformat(),
                    "imo": imo,
                    "status": status,
                    "loitering_hours": round(union_hours(intervals["loitering"], a, b), 6)
                    if complete
                    else None,
                    "ais_gap_hours": round(union_hours(intervals["gap"], a, b), 6)
                    if complete
                    else None,
                    "port_visits": sum(a <= stamp < b for stamp, _ in ports) if complete else None,
                    **{
                        f"port_visits_{country.lower()}": sum(
                            a <= stamp < b and location == country for stamp, location in ports
                        )
                        if complete
                        else None
                        for country in ("Iran", "elsewhere", "unknown")
                    },
                    "last_known_region": last[-1][1] if last else "unknown",
                    "last_region_event_end": last[-1][0].isoformat() if last else None,
                }
            )
    weekly = []
    for week, a, b in weeks:
        group = [
            r
            for r in per_week
            if r["week_start"] == week.date().isoformat() and r["status"] == "complete"
        ]
        weekly.append(
            {
                "iso_week": week.strftime("%G-W%V"),
                "week_start": week.date().isoformat(),
                "observed_window_start": a.isoformat(),
                "observed_window_end": b.isoformat(),
                "blockade_start": blockade.isoformat(),
                "contains_initial_blockade_start": a <= blockade < b,
                "contains_resumption": a <= resume < b,
                "contains_pause_start": a <= pause < b,
                "calendar_days": round((b - a).total_seconds() / 86400, 6),
                "mean_idle_tanker_equivalents": round(
                    sum(r["loitering_hours"] for r in group) / ((b - a).total_seconds() / 3600), 6
                ),
                "resolved_completed_vessels": len(group),
                "cohort_size": len(cohort),
                "idle_tanker_days": round(sum(r["loitering_hours"] for r in group) / 24, 6),
                "vessels_with_loitering": sum(r["loitering_hours"] > 0 for r in group),
                "vessels_with_ais_gap": sum(r["ais_gap_hours"] > 0 for r in group),
                "ais_gap_hours": round(sum(r["ais_gap_hours"] for r in group), 6),
                **{
                    f"vessels_with_port_visit_{c}": sum(r[f"port_visits_{c}"] > 0 for r in group)
                    for c in ("iran", "elsewhere", "unknown")
                },
                **{
                    f"port_visits_{c}": sum(r[f"port_visits_{c}"] for r in group)
                    for c in ("iran", "elsewhere", "unknown")
                },
            }
        )
    csv_file(out / "weekly.csv", weekly)
    csv_file(out / "vessel-weekly.csv", per_week)
    csv_file(out / "vessels.csv", vessels)
    (out / "weekly.json").write_text(
        json.dumps(
            {"attribution": "Powered by Global Fishing Watch", "job": job, "weeks": weekly},
            indent=2,
        )
        + "\n"
    )
    completed = [v for v in vessels if v["status"] == "complete"]
    totals = {
        name: {
            "loitering_hours": round(sum(v[f"{name}_loitering_hours"] for v in completed), 3),
            "ais_gap_hours": round(sum(v[f"{name}_gap_hours"] for v in completed), 3),
            "port_visits": sum(v[f"{name}_port_visits"] for v in completed),
            "calendar_days": (b - a).total_seconds() / 86400,
            **{
                f"port_visits_{c}": sum(v[f"{name}_port_visits_{c}"] for v in completed)
                for c in ("iran", "elsewhere", "unknown")
            },
        }
        for name, (a, b) in periods.items()
    }
    provider_counts = dict(Counter(provider_events.values()))
    lines = [
        "# Iran tanker fleet: descriptive event comparison",
        "",
        f"Current official-source cohort: {len(cohort)} tankers; {len(completed)} completed GFW backfills. Cutoff: {end.isoformat()}. Unresolved and failed vessels are listed separately, not counted as zero activity.",
        "",
        "Initial blockade: 13 April 2026 at 14:00 UTC. CENTCOM says it ran through 18 June. The pause boundary here is assumed to be 19 June at 00:00 UTC because the exact cessation time is unverified. Resumption: 14 July at 20:00 UTC. The after total includes the pause; the separate periods below expose that distinction.",
        "",
    ]
    before, after = totals["before"], totals["after"]
    before_rate = before["loitering_hours"] / 24 / before["calendar_days"]
    after_rate = after["loitering_hours"] / 24 / after["calendar_days"]
    if before_rate:
        change = (after_rate / before_rate - 1) * 100
        lines += [
            f"The returned offshore-loitering proxy changed from {before_rate:.2f} to {after_rate:.2f} tanker-equivalents per calendar day after the initial blockade, a {change:+.1f}% change. This does not demonstrate a blockade effect: source coverage and publication lag remain uncontrolled.",
            "",
        ]
    before_ports = before["port_visits"] / before["calendar_days"]
    after_ports = after["port_visits"] / after["calendar_days"]
    lines += [
        f"Returned port-visit starts changed from {before_ports:.2f} to {after_ports:.2f} per day across all countries. Iran port-visit starts were {before['port_visits_iran']} before and {after['port_visits_iran']} after, equivalent to {before['port_visits_iran'] / before['calendar_days']:.2f} and {after['port_visits_iran'] / after['calendar_days']:.2f} per day. Unequal period lengths make unnormalized totals misleading.",
        "",
    ]
    lines += [f"Unique downloaded provider events by type: {provider_counts}.", ""]
    if not provider_counts.get("encounter"):
        lines += [
            "No encounter events were returned. This does not establish that tanker meetings or transfers did not occur; encounter coverage for this cohort is not independently established.",
            "",
        ]
    for name, values in totals.items():
        rate = values["loitering_hours"] / 24 / values["calendar_days"]
        lines.append(
            f"{name.replace('_', ' ').capitalize()}: {values['loitering_hours']:,.1f} inferred loitering hours ({values['loitering_hours'] / 24:,.1f} tanker-days), averaging {rate:,.2f} idle-tanker equivalents per calendar day; {values['ais_gap_hours']:,.1f} AIS-gap hours and {values['port_visits']:,} port-visit events over {values['calendar_days']:.2f} days."
        )
    lines += [
        "",
        "Largest absolute changes in loitering hours per calendar day, after versus before the initial blockade:",
        "",
    ]
    for v in sorted(
        completed, key=lambda v: abs(v["loitering_rate_change_after_minus_before"]), reverse=True
    )[:5]:
        lines.append(
            f"- {v['name']} (IMO {v['imo']}): {v['before_loitering_hours_per_calendar_day']:.3f} before, {v['after_loitering_hours_per_calendar_day']:.3f} after; change {v['loitering_rate_change_after_minus_before']:+.3f}. These are candidates for manual review, not findings about motive or cargo. [Raw events](events/{v['imo']}.json)."
        )
    lines += [
        "",
        "These are associations, not an estimate of what the blockade caused. GFW loitering is inferred from AIS, not verified inactivity or cargo state. Its published definition uses average speed below 2 knots and average distance at least 20 nautical miles offshore, so the idle_tanker_days column is an offshore-loitering proxy, not total idle time. Gaps may be reception loss, so vessels with gaps are not confirmed dark vessels. Durations union overlapping intervals per vessel and event type, clip to week and study boundaries, and exclude missing end times. Port visits are counted by start time, with unknown countries kept separate. All returned provider confidence levels are retained and tallied in the quality counts. Loitering at anchorages remains in this analysis even where routine alerts suppress it.",
        "",
        "This is a present-day OFAC-defined cohort with documented Iran links, not the complete Iranian fleet or its historical composition. Designations can postdate the measured events. OFAC tanker categories include crude, product, chemical and LPG ships; tanker-days are not weighted by carrying capacity. Unequal periods are normalized by calendar days, not verified AIS observation coverage. Zero returned events do not establish zero activity. GFW events lag, recent weeks are incomplete, and a current partial week is not comparable to a complete week without normalization. Identity ambiguity is excluded. Regions are coarse event-position lookups, carried forward with the last event timestamp, not live positions. Concurrent events and policies are uncontrolled.",
        "",
        "UK machine-readable tanker rows were checked; no additional tanker with an explicit Iran nexus in those records qualified. The EU financial-sanctions CSV endpoint returned HTTP 403; EU maritime coverage is not established and is excluded, not treated as a verified empty list.",
        "",
        f"Latest accepted completed event: {provider_latest.isoformat() if provider_latest else 'none'}. Quality counters: {dict(quality)}.",
        "",
        "Blockade sources: " + " ; ".join(job["date_sources"]),
        "",
        "Method definitions: https://globalfishingwatch.org/our-apis/documentation/docs/v3/general-api-doc/data-caveats",
        "",
        "Powered by Global Fishing Watch.",
    ]
    (out / "findings.md").write_text("\n".join(lines) + "\n")
    (out / "analysis-stats.json").write_text(
        json.dumps(
            {
                "completed": len(completed),
                "cohort": len(cohort),
                "quality": dict(quality),
                "provider_event_types": provider_counts,
                "periods": totals,
                "latest_event": str(provider_latest),
            },
            indent=2,
        )
        + "\n"
    )
