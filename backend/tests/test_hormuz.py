import json
import re

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ship_tracker import demo_fixture, hormuz, leads

SDN = (
    '56927,"BENEDICT","vessel","IRAN-EO13846",-0- ,"TJMC128","Crude Oil Tanker",-0- ,-0- ,"Cameroon",-0- ,'
    '"Vessel Year of Build 2005; Vessel Registration Identification IMO 9293155; MMSI 613003709; '
    'Linked To: ELEVATE MARINE MANAGEMENT PRIVATE LIMITED."\n'
    '1,"SOMEONE","individual","SDGT",-0- ,-0- ,-0- ,-0- ,-0- ,-0- ,-0- ,"IMO 1234567"\n'
)


def test_parse_sdn_rows_keeps_vessels_only():
    v = hormuz.parse_sdn_rows(SDN)
    assert list(v) == [9293155]
    e = v[9293155]
    assert (e["name"], e["flag"], e["mmsi"], e["callsign"]) == (
        "BENEDICT",
        "Cameroon",
        613003709,
        "TJMC128",
    )
    assert e["linked_to"] == "ELEVATE MARINE MANAGEMENT PRIVATE LIMITED"


def test_name_differs_respects_alternate_names():
    e = {"name": "YURI", "aka": ["SOMERSET"]}
    assert hormuz.name_differs(e, ["COBA"])
    assert not hormuz.name_differs(e, ["somerset"])
    assert not hormuz.name_differs(e, ["YURI"])


def test_mmsi_country():
    assert hormuz.mmsi_country(750971010) == "Guyana"
    assert hormuz.mmsi_country(613003709) == "Cameroon"
    assert hormuz.mmsi_country(999000000) is None


# --- SYNTHETIC fixture: runs on a clean checkout, no private recordings needed ---


@pytest.fixture(scope="module")
def synth(tmp_path_factory):
    out = tmp_path_factory.mktemp("synthetic")
    r = demo_fixture.generate(out)
    by_name = {p["listing"]["name"]: p for p in r["packs"]}
    return out, r, by_name


@pytest.fixture
def client(synth, tmp_path, monkeypatch):
    out, _, _ = synth
    monkeypatch.setattr(leads, "HORMUZ", out / "cases" / "hormuz")
    monkeypatch.setattr(leads, "DEMO", out / "cases" / "demo_cases.json")
    monkeypatch.setattr(leads, "PACKS", out / "cases" / "sep" / "packs")
    monkeypatch.setattr(leads, "DECISIONS", tmp_path / "decisions.jsonl")
    app = FastAPI()
    app.include_router(leads.router)
    return TestClient(app)


def _case(synth, listed: str) -> str:
    return synth[2][listed]["case_id"]


def _rows(sentence: dict) -> dict:
    return dict(sentence["source"].get("rows") or [])


def test_fixture_is_marked_synthetic(synth):
    out, r, _ = synth
    assert r["watch"]["area"]["synthetic"] is True
    assert "SYNTHETIC" in r["watch"]["area"]["feed"]
    assert all(p["listing"]["name"].startswith("SYN ") for p in r["packs"])
    assert (out / "SYNTHETIC_README.txt").is_file()


def test_identity_lead_sentences_are_sourced_and_make_no_cargo_claim(client, synth):
    d = client.get(f"/api/leads/{_case(synth, 'SYN ALDER')}?record=1").json()
    assert d["kind"] == "identity" and d["author"] == "template"
    for s in d["sentences"]:
        assert s["source"]["label"] and s["source"]["detail"]
        assert not re.search(r"\b(smuggl|evad|illegal|transferred oil|carrying)", s["text"], re.I)
    assert "not a violation" in d["sentences"][-1]["text"]
    assert d["t0"] is None


def test_span_is_reported_apart_from_recording_windows_and_never_clamped(client, synth):
    d = client.get(f"/api/leads/{_case(synth, 'SYN ALDER')}").json()
    track = next(s for s in d["sentences"] if s["source"]["kind"] == "track")
    rows = _rows(track)
    span = float(rows["span, first to last fix"].split()[0])
    assert span > 94.4  # crosses the break between windows; reported as measured
    assert rows["recording windows"] == "94.4 h total across 2 windows"
    assert "heard for" not in rows
    body = json.dumps(d)
    assert "most of its day" not in body
    assert not re.search(r"h of 9\d h", body)
    cov = next(c for c in d["contrary"] if "recording windows total" in c)
    assert f"spanning {span:.1f} hours" in cov and "94.4 hours" in cov
    assert "break between recording windows" in cov


def test_single_fix_shows_count_without_duration(client, synth):
    d = client.get(f"/api/leads/{_case(synth, 'SYN OPAL')}").json()
    track = next(s for s in d["sentences"] if s["source"]["kind"] == "track")
    assert "one position" in track["text"]
    assert "hours apart" not in track["text"]
    assert "span, first to last fix" not in _rows(track)
    assert any("one position" in c for c in d["contrary"])


def test_matching_name_gets_matching_copy(client, synth):
    d = client.get(f"/api/leads/{_case(synth, 'SYN GARNET')}").json()
    assert d["comparison"]["name_differs"] is False
    assert "same name" in d["sentences"][0]["text"]
    assert "matches" in d["sentences"][-1]["text"]
    body = json.dumps(d).lower()
    assert "new name" not in body and "renamed to" not in body
    assert d["title"] == "SYN GARNET, listed under the same name"


def test_differing_name_is_compared_not_dated(client, synth):
    d = client.get(f"/api/leads/{_case(synth, 'SYN ALDER')}").json()
    c = d["comparison"]
    assert c["listed_name"] == "SYN ALDER" and c["ais_names"] == ["SYN BIRCH"]
    assert "does not show when" in c["note"]
    assert c["static_reports_synthesized"] and "synthesized" in c["note"]
    rows = _rows(d["sentences"][0])
    assert rows["OFAC listing"] == "SYN ALDER" and rows["AIS name"] == "SYN BIRCH"
    assert rows["OFAC source"].startswith("https://")
    assert "synthesized" in d["sentences"][0]["source"]["detail"]


def test_movement_never_defaults_to_holding_position(client, synth):
    d = client.get(f"/api/leads/{_case(synth, 'SYN QUARTZ')}").json()
    text = next(s for s in d["sentences"] if s["source"]["kind"] == "track")["text"]
    assert "holding position" not in text
    assert "median of" in text and "at anchor" in text
    assert "disagree" in text


def test_extreme_speed_is_flagged(client, synth):
    d = client.get(f"/api/leads/{_case(synth, 'SYN SABLE')}").json()
    text = next(s for s in d["sentences"] if s["source"]["kind"] == "track")["text"]
    assert "implausible" in text and "64.0" in text


def test_mmsi_country_code_wording(client, synth):
    d = client.get(f"/api/leads/{_case(synth, 'SYN ALDER')}").json()
    body = json.dumps(d)
    assert "MMSI country code" in body
    assert "MMSI and call sign point to" not in body


def test_hormuz_opening_record_copy_has_no_clock_times_or_traffic_identity(client):
    o = client.get("/api/opening?area=hormuz&record=1").json()
    assert o["identity"]["listed_name"] == "SYN ALDER"
    assert o["identity"]["broadcast_name"] == "SYN BIRCH"
    assert "mmsi" not in o["identity"] and o["t0"] is None
    assert o["track"]["points"][0][2] == 0
    assert all(len(p) == 2 for p in o["traffic"])
    assert not re.search(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", json.dumps(o))
    assert o["stats"]["listed_heard"] == len(o["fleet"])
    assert o["synthetic"] is True


def test_opening_carries_stable_ids_and_snapshot_caveat(client):
    o = client.get("/api/opening?area=hormuz").json()
    assert all(s["imo"] and s["case_id"] == f"h{s['imo']}" for s in o["fleet"])
    assert len({s["case_id"] for s in o["fleet"]}) == len(o["fleet"])
    members = o["cluster"]["members"]
    assert len(members) == 7 and all(m["case_id"] == f"h{m['imo']}" for m in members)
    assert o["cluster"]["report_spread_min"] == 18
    assert "not a single snapshot" in o["cluster"]["note"]
    assert o["stats"]["span_hours"] > o["stats"]["recording_hours"]
    assert o["stats"]["span_crosses_break"] is True


def test_duplicate_ais_names_keep_distinct_ids(client):
    idx = client.get("/api/leads").json()["leads"]
    cedar = [x for x in idx if x.get("broadcast_name") == "SYN CEDAR"]
    assert len(cedar) == 2 and len({x["imo"] for x in cedar}) == 2


def test_identity_lead_takes_decisions_on_the_private_router(client, synth):
    cid = _case(synth, "SYN ALDER")
    r = client.post(f"/api/leads/{cid}/decision", json={"decision": "needs_evidence"})
    assert r.json()["decision"] == "needs_evidence"
    assert client.get(f"/api/leads/{cid}/tracks").status_code == 404


def test_missing_case_data_is_a_clear_503(tmp_path, monkeypatch):
    monkeypatch.setattr(leads, "HORMUZ", tmp_path / "nothing")
    monkeypatch.setattr(leads, "DEMO", tmp_path / "demo_cases.json")
    app = FastAPI()
    app.include_router(leads.router)
    r = TestClient(app).get("/api/opening?area=hormuz")
    assert r.status_code == 503 and "source-only checkout" in r.json()["detail"]
    assert leads.data_problems()


def test_old_packs_get_corrected_notes_at_serve_time(client, synth):
    out, _, by_name = synth
    cid = by_name["SYN ALDER"]["case_id"]
    p = out / "cases" / "hormuz" / "packs" / cid / "facts.json"
    f = json.loads(p.read_text())
    f["evidence"]["contrary_evidence"] = ["so most of its day is not seen."]
    p.write_text(json.dumps(f))
    try:
        d = client.get(f"/api/leads/{cid}").json()
        assert "most of its day" not in json.dumps(d["contrary"])
    finally:
        p.write_text(json.dumps(by_name["SYN ALDER"]))


# --- Real packs, when this machine has them ---


@pytest.fixture
def real_client(tmp_path, monkeypatch):
    if not (leads.HORMUZ / "packs" / "h9293155" / "facts.json").is_file():
        pytest.skip("real Hormuz packs are not in this checkout (private data, not in Git)")
    monkeypatch.setattr(leads, "DECISIONS", tmp_path / "decisions.jsonl")
    app = FastAPI()
    app.include_router(leads.router)
    return TestClient(app)


def test_real_opening_names(real_client):
    o = real_client.get("/api/opening?area=hormuz&record=1").json()
    assert (
        o["identity"]["listed_name"] == "BENEDICT" and o["identity"]["broadcast_name"] == "EL NEO"
    )
    body = real_client.get("/api/leads/h9293155").text
    assert "most of its day" not in body and "holding position" not in body


def test_runs_split_on_feed_wide_silence():
    from ship_tracker.hormuz import runs

    r = runs(
        ["2026-12-08T00:00:00+00:00", "2026-12-08T02:00:00+00:00", "2026-12-09T00:00:00+00:00"]
    )
    assert [x["hours"] for x in r] == [2.0, 0.0]


def test_coverage_note_cases():
    w = {"hours": 94.4, "runs": [{"start": "a", "end": "b"}, {"start": "c", "end": "d"}]}
    assert hormuz.coverage_note({"fixes": 0, "hours": 0}, w).startswith(
        "The feed sent static reports"
    )
    one = hormuz.coverage_note({"fixes": 1, "hours": 0}, w)
    assert "one position" in one and "hours from first" not in one
    many = hormuz.coverage_note({"fixes": 76, "hours": 102.6, "points": []}, w)
    assert many.startswith("76 positions spanning 102.6 hours")
    assert "The two recording windows total 94.4 hours." in many


def test_mmsi_codes_match_itu_table():
    from ship_tracker.hormuz import LANDLOCKED, mmsi_country

    assert mmsi_country(350708000) == "Nicaragua"
    assert mmsi_country(351000000) == "Panama"
    assert {mmsi_country(m) for m in (655372000, 656607000, 649239000, 611000248)} == LANDLOCKED


def test_cluster_needs_every_pair_close_and_stopped():
    from ship_tracker.hormuz import cluster

    def ship(i, lat, lon, sog):
        f = {
            "imo": i,
            "listed_name": f"L{i}",
            "broadcast_name": f"B{i}",
            "name_differs": True,
            "mmsis": [i],
            "destinations": [],
        }
        return f, [("2026-12-12T10:00:00+00:00", lat, lon, sog, 1)]

    ships = [
        ship(1, 25.70, 54.90, 0.1),
        ship(2, 25.70, 55.10, 0.2),
        ship(3, 25.80, 55.00, 0.0),
        ship(4, 25.70, 55.40, 0.0),
        ship(5, 25.71, 54.95, 9.0),
    ]
    c = cluster([f for f, _ in ships], {f["imo"]: p for f, p in ships}, "2026-12-12")
    assert [m["imo"] for m in c["members"]] == [1, 2, 3]
    assert c["span_km"] <= 30
