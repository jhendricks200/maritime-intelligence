import csv
import io
import json
from datetime import UTC, datetime, timedelta

import pytest
from test_gfw_poller import EVENT, prepare
from test_rule_sql import connection as connection

from ship_tracker.evidence import ELIGIBLE
from ship_tracker.fleet_analysis import port_country, union_hours
from ship_tracker.fleet_cohort import ofac_cohort
from ship_tracker.gfw_poller import store_events


def test_union_clips_overlaps_and_week_boundary():
    start = datetime(2026, 1, 5, tzinfo=UTC)
    intervals = [
        (start - timedelta(hours=5), start + timedelta(hours=2)),
        (start + timedelta(hours=1), start + timedelta(hours=4)),
        (start + timedelta(hours=7), start + timedelta(hours=12)),
    ]
    assert union_hours(intervals, start, start + timedelta(hours=10)) == 7


def test_country_unknown_is_not_elsewhere():
    assert port_country({"port_visit": {"intermediateAnchorage": {"flag": "IRN"}}}) == "Iran"
    assert port_country({}) == "unknown"


def test_sdgt_alone_and_bad_imo_are_rejected():
    stream = io.StringIO()
    writer = csv.writer(stream)
    for index, program, imo in [
        (1, "SDGT", "9356593"),
        (2, "IRAN", "9356593"),
        (3, "IRAN", "9356594"),
    ]:
        writer.writerow(
            [
                index,
                "SHIP",
                "vessel",
                program,
                "",
                "",
                "Oil Tanker",
                "",
                "",
                "Panama",
                "",
                f"IMO {imo}",
            ]
        )
    good, bad = ofac_cohort(stream.getvalue())
    assert [r["record_id"] for r in good] == ["2"]
    assert len(bad) == 2


@pytest.mark.asyncio
async def test_historical_flag_survives_live_repoll_and_export_all(connection):
    pool = await prepare(connection)
    event = {**EVENT, "type": "port_visit"}
    assert await store_events(pool, [event], "backfill:imo:9356593", {}, backfill=True) == 0
    await store_events(pool, [event], "imo:9356593", {})
    details = json.loads(await pool.fetchval("SELECT details FROM anomalies"))
    assert details["historical_backfill"] is True
    assert await pool.fetchval(f"SELECT count(*) FROM anomalies a WHERE {ELIGIBLE}", True) == 0
    assert await pool.fetchval("SELECT type FROM anomalies") == "port_visit"


def test_weekly_outputs_keep_missing_separate_and_normalize(tmp_path):
    from ship_tracker.fleet_analysis import build_outputs

    job = {
        "start": "2026-01-01T00:00:00Z",
        "as_of": "2026-09-19T00:00:00Z",
        "blockade_start": "2026-04-13T14:00:00Z",
        "pause_start_assumption": "2026-06-19T00:00:00Z",
        "resumption": "2026-07-14T20:00:00Z",
        "date_sources": [],
    }
    (tmp_path / "events").mkdir()
    (tmp_path / "identities").mkdir()
    (tmp_path / "events/9356593.json").write_text(json.dumps([EVENT, EVENT]))
    (tmp_path / "identities/9356593.json").write_text(json.dumps([{"id": "v-1", "imo": 9356593}]))
    cohort = [{"imo": 9356593, "source_name": "A"}, {"imo": 9218478, "source_name": "B"}]
    build_outputs(
        tmp_path,
        job,
        cohort,
        {"vessels": {"9356593": {"status": "complete"}, "9218478": {"status": "unresolved"}}},
    )
    weekly = json.loads((tmp_path / "weekly.json").read_text())["weeks"]
    assert sum(w["idle_tanker_days"] for w in weekly) == 1
    assert all(w["resolved_completed_vessels"] == 1 for w in weekly)
    vessels = list(csv.DictReader((tmp_path / "vessels.csv").open()))
    assert vessels[1]["after_loitering_hours"] == ""
    assert float(vessels[0]["after_loitering_hours"]) == 24


@pytest.mark.asyncio
async def test_backfill_budget_blocks_before_request(tmp_path, monkeypatch):
    from ship_tracker import fleet_backfill

    monkeypatch.setattr(fleet_backfill, "OUT", tmp_path)
    (tmp_path / "request-budget.json").write_text(
        json.dumps({"date": datetime.now(UTC).date().isoformat(), "requests": 8000})
    )
    async with fleet_backfill.FleetClient(token="test-only") as client:
        with pytest.raises(fleet_backfill.BudgetPause):
            await client.search_vessels("9356593", limit=50)


@pytest.mark.asyncio
async def test_batched_backfill_resumes_without_global_fallback(connection, tmp_path, monkeypatch):
    from ship_tracker import fleet_backfill

    pool = await prepare(connection)
    monkeypatch.setattr(fleet_backfill, "OUT", tmp_path)
    job = {
        "start": "2026-01-01T00:00:00+00:00",
        "as_of": "2026-09-19T00:00:00+00:00",
        "query_end_exclusive": "2026-09-20T00:00:00+00:00",
        "blockade_start": "2026-04-13T14:00:00Z",
        "pause_start_assumption": "2026-06-19T00:00:00Z",
        "resumption": "2026-07-14T20:00:00Z",
        "date_sources": [],
    }
    cohort = [{"imo": 9356593, "source_name": "A"}, {"imo": 9218478, "source_name": "B"}]
    (tmp_path / "job.json").write_text(json.dumps(job))
    (tmp_path / "cohort.json").write_text(json.dumps(cohort))

    class FakeClient:
        event_calls = 0

        def __init__(self):
            self.responses = []

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def search_vessels(self, query, limit):
            self.responses.append({"query": query})
            assert limit == 50
            return [{"id": "v-1", "imo": 9356593}] if query == "9356593" else []

        async def events(self, *args, **kwargs):
            assert kwargs["vessel_ids"] == ["v-1"]
            FakeClient.event_calls += 1
            return [EVENT]

    monkeypatch.setattr(fleet_backfill, "FleetClient", FakeClient)
    assert await fleet_backfill.run_backfill(pool)
    assert await fleet_backfill.run_backfill(pool)
    assert FakeClient.event_calls == 1
    assert json.loads((tmp_path / "unresolved.json").read_text())[0]["imo"] == 9218478
    assert await pool.fetchval(f"SELECT count(*) FROM anomalies a WHERE {ELIGIBLE}", True) == 0


def test_iran_nexus_requires_exact_non_vessel_link():
    stream = io.StringIO()
    writer = csv.writer(stream)
    writer.writerow([1, "STAR", "vessel", "IRAN", "", "", "Tanker", "", "", "", "", "IMO 9356593"])
    writer.writerow([2, "STAR OCEAN SHIPPING", "-0-", "SDGT", "", "", "", "", "", "", "", ""])
    writer.writerow(
        [
            3,
            "FALSE MATCH",
            "vessel",
            "SDGT",
            "",
            "",
            "Tanker",
            "",
            "",
            "Panama",
            "",
            "IMO 9218478; Linked To: STAR OCEAN SHIPPING.",
        ]
    )
    writer.writerow([4, "IRAN OWNER", "-0-", "IFSR", "", "", "", "", "", "", "", ""])
    writer.writerow(
        [
            5,
            "EXACT MATCH",
            "vessel",
            "SDGT",
            "",
            "",
            "Tanker",
            "",
            "",
            "Panama",
            "",
            "IMO 9357183; Linked To: IRAN OWNER.",
        ]
    )
    writer.writerow(
        [
            6,
            "PREFIX MATCH",
            "vessel",
            "SDGT",
            "",
            "",
            "Tanker",
            "",
            "",
            "Panama",
            "",
            "IMO 9569695; Linked To: IRAN OWNER TWO.",
        ]
    )
    good, rejected = ofac_cohort(stream.getvalue())
    assert {r["record_id"] for r in good} == {"1", "5"}
    assert {r["record_id"] for r in rejected} == {"3", "6"}


def test_coarse_region_keeps_fujairah_outside_persian_gulf():
    from ship_tracker.fleet_analysis import region

    assert region({"lat": 25.12, "lon": 56.36}) == "Gulf of Oman"
    assert region({"lat": 27.5, "lon": 52.5}) == "Persian Gulf"
