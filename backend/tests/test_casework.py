from datetime import UTC, datetime, timedelta

from ship_tracker.casework import (
    BinObs,
    Footprint,
    gap_counts,
    length_rule,
    qualifies,
    split_episodes,
)

T0 = datetime(2026, 9, 20, tzinfo=UTC)


def _bins(dists, start=T0, slow=True):
    return [
        BinObs(bin=start + timedelta(minutes=10 * i), dist_m=d, slow=slow)
        for i, d in enumerate(dists)
    ]


def test_steady_pair_for_three_hours_is_one_qualifying_episode():
    eps = split_episodes(_bins([120.0] * 18))
    assert len(eps) == 1 and eps[0].duration_min == 180 and qualifies(eps[0])


def test_short_silence_is_bridged_but_a_long_one_splits():
    obs = _bins([100.0] * 9) + _bins([100.0] * 9, start=T0 + timedelta(minutes=90 + 50))
    assert len(split_episodes(obs)) == 1  # 50 min unheard: bridged
    obs = _bins([100.0] * 9) + _bins([100.0] * 9, start=T0 + timedelta(minutes=90 + 70))
    assert len(split_episodes(obs)) == 2  # 70 min unheard: split


def test_heard_apart_breaks_the_episode_even_if_brief():
    eps = split_episodes(_bins([100.0] * 9 + [900.0] + [100.0] * 9))
    assert len(eps) == 2 and not any(qualifies(e) for e in eps)


def test_moving_pair_is_not_an_encounter():
    assert split_episodes(_bins([100.0] * 18, slow=False)) == []


def test_unsteady_distance_fails():
    eps = split_episodes(_bins([20.0, 190.0] * 9))
    assert len(eps) == 1 and not qualifies(eps[0])


def test_length_rule():
    assert length_rule("tanker", 180.0, "tanker", 90.0) is True  # bunkering-size partner allowed
    assert length_rule("cargo", 180.0, "tanker", 90.0) is False  # the big ship must be the tanker
    assert length_rule("tanker", 120.0, "tanker", 120.0) is False
    assert length_rule("tanker", 180.0, "tug", 30.0) is False
    assert length_rule("tanker", 180.0, "tanker", None) is None


def test_gap_counts_needs_every_check():
    ok = dict(
        collector_running=True,
        steady_before=True,
        comparable_neighbours_kept_reporting=True,
        near_coverage_edge=False,
    )
    assert gap_counts(ok)
    for k in ok:
        bad = {**ok, k: not ok[k]}
        assert not gap_counts(bad)


def test_near_edge_uses_coverage_longitude_and_box_edges():
    fp = Footprint(1.0, 2.0, 103.0, 105.0, edge_lon=104.2)
    assert fp.near_edge(1.3, 104.27)  # where EXONAVE was picked up again
    assert not fp.near_edge(1.2, 103.9)
    assert fp.near_edge(1.02, 103.9)


def _pack(i, a, b, frac=0.9, rule=True):
    ship = {"ship_type": "tanker", "length_m": 200.0, "nav_status_during": {"at anchor": 5}}
    return {
        "case_id": f"c{i}",
        "evidence": {
            "ship_A": {**ship, "mmsi": a},
            "ship_B": {**ship, "mmsi": b},
            "both_heard_frac": frac,
            "flags": {"length_rule": rule},
        },
    }


def test_testsets_keep_pairs_together_and_exclude_demo():
    from ship_tracker.testsets import draw

    packs = [_pack(i, 100 + i, 200 + i, frac=0.5 if i % 4 == 0 else 0.9) for i in range(80)]
    packs.append(_pack(999, 100, 200))  # same pair as c0: must land in c0's set
    r = draw(packs, {"c5"}, seed=1)
    sets = {name: set(r[name]) for name in ("development", "sealed", "timed")}
    assert all("c5" not in s for s in sets.values())
    assert not (sets["development"] & sets["sealed"] or sets["sealed"] & sets["timed"])
    home = [n for n, s in sets.items() if "c0" in s]
    assert all(("c999" in sets[n]) for n in home)
    assert len(r["sealed"]) >= 40


def test_public_copy_hides_unlisted_identity_times_and_coordinates():
    import json
    from pathlib import Path

    from ship_tracker.public_copy import check, public

    packs = sorted(Path(__file__).resolve().parents[2].glob("outputs/cases/sep/packs/*/facts.json"))
    if packs:
        f = json.loads(packs[0].read_text())
    else:  # clean checkout: the real packs are private, use a SYNTHETIC one
        from synthetic_packs import encounter_pack

        f = encounter_pack()
    p = public(f)
    s = json.dumps(p)
    assert check(p) == []
    for tag in ("A", "B"):
        if not f["status"][f"ship_{tag}_listed"]:
            assert str(f["evidence"][f"ship_{tag}"]["mmsi"]) not in s
            name = f["evidence"][f"ship_{tag}"]["name"]
            assert not name or name not in s


def test_satellite_nearest_scene():
    from ship_tracker import satellite

    sq = [(103.0, 1.0), (104.0, 1.0), (104.0, 2.0), (103.0, 2.0), (103.0, 1.0)]
    scenes = [
        {
            "product": "S2_far",
            "mission": "S2",
            "t": "2026-09-18T03:05:00Z",
            "cloud_cover_pct": 5.0,
            "ring": sq,
        },
        {
            "product": "S2_near",
            "mission": "S2",
            "t": "2026-09-21T03:15:00Z",
            "cloud_cover_pct": 80.0,
            "ring": sq,
        },
        {
            "product": "S2_off",
            "mission": "S2",
            "t": "2026-09-20T12:00:00Z",
            "cloud_cover_pct": 0.0,
            "ring": [(105, 1), (106, 1), (106, 2), (105, 2), (105, 1)],
        },
    ]
    s = satellite.for_case(
        scenes, 103.5, 1.5, "2026-09-20T10:00:00+00:00", "2026-09-20T14:00:00+00:00"
    )
    assert s["optical"]["product"] == "S2_near"
    assert s["optical"]["hours_between_image_and_event"] == 13.2
    assert s["radar"] is None and s["inspected"] is False
    assert "not been looked at" in satellite.contrary_note(s)
    inside = satellite.for_case(
        scenes, 103.5, 1.5, "2026-09-21T00:00:00+00:00", "2026-09-21T06:00:00+00:00"
    )
    assert inside["optical"]["during_event"] is True


def test_public_copy_drops_scene_product():
    from ship_tracker.public_copy import check, public

    f = {
        "case_id": "cx",
        "evidence": {
            "window": {
                "start": "2026-09-20T10:00:00+00:00",
                "end": "2026-09-20T14:00:00+00:00",
                "duration_h": 4,
            },
            "ship_A": {"name": "A"},
            "ship_B": {"name": "B"},
            "satellite": {
                "optical": {
                    "product": "S2A_MSIL2A_20260920T031151",
                    "image_time": "2026-09-21T03:15:00Z",
                }
            },
        },
        "status": {},
    }
    p = public(f)
    assert "product" not in p["evidence"]["satellite"]["optical"]
    assert not check(p)
