# alegerea analizei reprezentative a unui CME (D8) si provenienta ei pe CmeEvent;
# testele pornesc din contract si din date DONKI reale (fixtures/donki/cme_sample.json)

import json
import logging
from datetime import date, datetime
from pathlib import Path

import httpx
import pytest

import app.services.nasa_donki as donki
from app.services.nasa_donki import (analysis_id, fetch_cmes, ranked_analyses,
                                     select_representative_analysis)

REAL_CLIENT = httpx.Client
SAMPLE = json.loads((Path(__file__).parent / "fixtures" / "donki" / "cme_sample.json").read_text())
LINK = "https://ccmc.gsfc.nasa.gov/DONKI/view/CMEAnalysis/{}/-1"
CME_ID = "2024-05-08T12:24:00-CME-001"


def real_cme(activity_id):
    return next(c for c in SAMPLE if c["activityID"] == activity_id)


def make(n, feature="LE", accurate=True, submitted="2024-05-01T10:00Z", **changes):
    item = {"isMostAccurate": accurate, "featureCode": feature, "submissionTime": submitted,
            "link": LINK.format(n), "speed": 500.0, "halfAngle": 30.0, "type": "C",
            "enlilList": None}
    item.update(changes)
    return item


def ids(analyses):
    return [analysis_id(a) for a in analyses]


def serve(monkeypatch, body):
    def client_factory(**kwargs):
        transport = httpx.MockTransport(lambda request: httpx.Response(200, json=body))
        return REAL_CLIENT(transport=transport, **kwargs)

    monkeypatch.setattr(donki.httpx, "Client", client_factory)


def fetch_one(monkeypatch, cme):
    serve(monkeypatch, [cme])
    (event,) = fetch_cmes(date(2024, 5, 1), date(2024, 5, 31))
    return event


def synthetic_cme(analyses):
    return {"activityID": "2024-05-10T10:00:00-CME-001", "startTime": "2024-05-10T10:00Z",
            "cmeAnalyses": analyses}


# ---------- analysis_id ----------

@pytest.mark.parametrize("link, expected", [
    ("https://ccmc.gsfc.nasa.gov/DONKI/view/CMEAnalysis/30565/-1", 30565),
    ("https://ccmc.gsfc.nasa.gov/DONKI/view/CMEAnalysis/7/-1", 7),
])
def test_analysis_id_from_link(link, expected):
    assert analysis_id({"link": link}) == expected


@pytest.mark.parametrize("item", [
    {},
    {"link": None},
    {"link": 123},
    {"link": ""},
    {"link": "https://ccmc.gsfc.nasa.gov/DONKI/view/WSA-ENLIL/30565/-1"},
    {"link": "https://ccmc.gsfc.nasa.gov/DONKI/view/CMEAnalysis/abc/-1"},
    {"link": "https://ccmc.gsfc.nasa.gov/DONKI/view/CMEAnalysis//-1"},
])
def test_analysis_id_is_none_for_invalid_links(item):
    assert analysis_id(item) is None


# ---------- ordinea de preferinta ----------

def test_real_most_accurate_le_is_preferred_over_most_accurate_sh():
    # 2024-05-08: LE 30565 (type C) si SH 30573 (type O) sunt amandoua "most accurate"
    analyses = real_cme(CME_ID)["cmeAnalyses"]
    by_id = {analysis_id(a): a for a in analyses}
    assert by_id[30565]["isMostAccurate"] is True and by_id[30565]["featureCode"] == "LE"
    assert by_id[30573]["isMostAccurate"] is True and by_id[30573]["featureCode"] == "SH"
    assert (by_id[30565]["speed"], by_id[30565]["type"]) == (776.0, "C")
    assert (by_id[30573]["speed"], by_id[30573]["type"]) == (1156.0, "O")

    chosen = select_representative_analysis(CME_ID, analyses)

    assert analysis_id(chosen) == 30565
    assert ids(ranked_analyses(CME_ID, analyses)) == [30565, 30573]


def test_most_accurate_beats_a_newer_non_accurate_le():
    analyses = [make(1, "LE", accurate=False, submitted="2024-05-02T10:00Z"),
                make(2, "SH", accurate=True, submitted="2024-05-01T10:00Z")]

    assert analysis_id(select_representative_analysis("X", analyses)) == 2


def test_without_most_accurate_le_comes_first_even_if_older():
    analyses = [make(1, "SH", accurate=False, submitted="2024-05-03T10:00Z"),
                make(2, "LE", accurate=False, submitted="2024-05-01T10:00Z"),
                make(3, "TE", accurate=False, submitted="2024-05-02T10:00Z")]

    ranked = ranked_analyses("X", analyses)

    assert ids(ranked) == [2, 1, 3]


def test_without_most_accurate_and_le_latest_submission_wins():
    analyses = [make(5, "SH", accurate=False, submitted="2024-05-01T10:00Z"),
                make(1, "TE", accurate=False, submitted="2024-05-03T10:00Z"),
                make(9, None, accurate=False, submitted="2024-05-02T10:00Z")]

    assert ids(ranked_analyses("X", analyses)) == [1, 9, 5]


def test_several_le_latest_submission_wins():
    analyses = [make(1, "LE", submitted="2024-05-01T10:00Z"),
                make(2, "LE", submitted="2024-05-01T12:00Z"),
                make(3, "LE", submitted="2024-05-01T11:00Z")]

    assert ids(ranked_analyses("X", analyses)) == [2, 3, 1]


def test_equal_submission_time_larger_id_wins():
    analyses = [make(10, "LE"), make(30, "LE"), make(20, "LE")]

    assert ids(ranked_analyses("X", analyses)) == [30, 20, 10]


def test_input_order_does_not_matter():
    analyses = [make(1, "SH", accurate=False), make(2, "LE", accurate=True),
                make(3, "LE", accurate=False, submitted="2024-05-09T10:00Z")]

    forward = ids(ranked_analyses("X", analyses))
    backward = ids(ranked_analyses("X", list(reversed(analyses))))

    assert forward == backward == [2, 3, 1]


def test_is_most_accurate_that_is_not_a_bool_counts_as_false():
    analyses = [make(1, "SH", accurate="true", submitted="2024-05-05T10:00Z"),
                make(2, "SH", accurate=True, submitted="2024-05-01T10:00Z"),
                make(3, "SH", accurate=1, submitted="2024-05-06T10:00Z")]

    ranked = ranked_analyses("X", analyses)

    assert ids(ranked)[0] == 2
    assert set(ids(ranked)) == {1, 2, 3}


def test_missing_is_most_accurate_and_feature_code_are_kept_as_candidates():
    bare = make(4)
    del bare["isMostAccurate"]
    del bare["featureCode"]

    assert ids(ranked_analyses("X", [bare])) == [4]


def test_select_returns_the_first_of_ranked():
    analyses = [make(1, "SH", accurate=False), make(2, "LE", accurate=True)]

    assert (select_representative_analysis("X", analyses)
            is ranked_analyses("X", analyses)[0])


@pytest.mark.parametrize("analyses", [None, []])
def test_no_analyses_means_no_representative(analyses):
    assert select_representative_analysis("X", analyses) is None
    assert ranked_analyses("X", analyses) == []


# ---------- duplicate ----------

def test_identical_duplicate_collapses_to_one_entry():
    analyses = [make(7), make(7), make(8, "SH", accurate=False)]

    ranked = ranked_analyses("X", analyses)

    assert ids(ranked) == [7, 8]


def test_identical_duplicate_with_reordered_keys_is_still_identical(caplog):
    first = make(7)
    second = dict(reversed(list(first.items())))

    with caplog.at_level(logging.WARNING):
        ranked = ranked_analyses("X", [first, second])

    assert ids(ranked) == [7]
    assert "duplicate conflict" not in caplog.text


def test_contradictory_duplicate_excludes_every_entry_of_that_id(caplog):
    analyses = [make(7, "TE"), make(7, "COR"), make(8, "SH", accurate=False)]

    with caplog.at_level(logging.WARNING):
        ranked = ranked_analyses("2024-05-10T10:00:00-CME-001", analyses)

    assert ids(ranked) == [8]
    messages = [r.getMessage() for r in caplog.records]
    assert any("DONKI duplicate conflict" in m and "2024-05-10T10:00:00-CME-001" in m
               and "CMEAnalysis 7" in m and "excluded" in m for m in messages)


def test_real_31203_te_cor_conflict_is_excluded_and_le_31202_is_selected(caplog):
    activity = "2024-05-29T14:48:00-CME-001"
    analyses = real_cme(activity)["cmeAnalyses"]
    conflicting = [a for a in analyses if analysis_id(a) == 31203]
    assert sorted(a["featureCode"] for a in conflicting) == ["COR", "TE"]

    with caplog.at_level(logging.WARNING):
        ranked = ranked_analyses(activity, analyses)
        chosen = select_representative_analysis(activity, analyses)

    assert analysis_id(chosen) == 31202
    assert chosen["featureCode"] == "LE"
    assert ids(ranked) == [31202, 31201]
    assert any("DONKI duplicate conflict" in r.getMessage() and "31203" in r.getMessage()
               and activity in r.getMessage() for r in caplog.records)


# ---------- candidati invalizi ----------

@pytest.mark.parametrize("bad_link", [
    None,
    "",
    "https://ccmc.gsfc.nasa.gov/DONKI/view/CMEAnalysis/abc/-1",
    "https://ccmc.gsfc.nasa.gov/DONKI/view/WSA-ENLIL/5/-1",
    "not a link",
])
def test_invalid_link_is_excluded_with_warning(bad_link, caplog):
    analyses = [make(1, "SH", accurate=False), make(2, "LE", link=bad_link)]

    with caplog.at_level(logging.WARNING):
        ranked = ranked_analyses("2024-05-10T10:00:00-CME-001", analyses)

    assert ids(ranked) == [1]
    assert any("2024-05-10T10:00:00-CME-001" in r.getMessage() and r.levelno == logging.WARNING
               for r in caplog.records)


def test_missing_link_is_excluded():
    broken = make(2, "LE")
    del broken["link"]

    assert ids(ranked_analyses("X", [make(1, "SH", accurate=False), broken])) == [1]


@pytest.mark.parametrize("bad_time", [None, "", "not-a-date", 12345])
def test_invalid_submission_time_is_excluded_with_warning(bad_time, caplog):
    analyses = [make(1, "SH", accurate=False), make(2, "LE", submissionTime=bad_time)]

    with caplog.at_level(logging.WARNING):
        ranked = ranked_analyses("2024-05-10T10:00:00-CME-001", analyses)

    assert ids(ranked) == [1]
    assert any("2024-05-10T10:00:00-CME-001" in r.getMessage() for r in caplog.records)


def test_missing_submission_time_is_excluded():
    broken = make(2, "LE")
    del broken["submissionTime"]

    assert ids(ranked_analyses("X", [make(1, "SH", accurate=False), broken])) == [1]


def test_only_invalid_candidates_means_no_representative():
    analyses = [make(1, link="nope"), make(2, submissionTime=None)]

    assert select_representative_analysis("X", analyses) is None
    assert ranked_analyses("X", analyses) == []


# ---------- provenienta pe CmeEvent ----------

def test_event_carries_the_provenance_of_the_representative_analysis(monkeypatch):
    serve(monkeypatch, SAMPLE)

    events = fetch_cmes(date(2024, 5, 1), date(2024, 5, 31))
    event = next(e for e in events if e.id == CME_ID)

    assert event.speed_km_s == 776.0
    assert event.half_angle_deg == 45.0
    assert event.cme_type == "C"
    assert event.analysis_feature_code == "LE"
    assert event.analysis_submission_time == datetime(2024, 5, 8, 16, 38)


def test_event_of_the_29_may_uses_le_31202_not_the_conflicting_pair(monkeypatch):
    serve(monkeypatch, SAMPLE)

    events = fetch_cmes(date(2024, 5, 1), date(2024, 5, 31))
    event = next(e for e in events if e.id == "2024-05-29T14:48:00-CME-001")

    assert (event.speed_km_s, event.half_angle_deg, event.cme_type) == (812.0, 45.0, "C")
    assert event.analysis_feature_code == "LE"
    assert event.analysis_submission_time == datetime(2024, 5, 29, 20, 39)


def test_event_without_analyses_has_no_provenance(monkeypatch):
    serve(monkeypatch, SAMPLE)

    events = fetch_cmes(date(2024, 5, 1), date(2024, 5, 31))
    event = next(e for e in events if e.id == "2026-11-28T16:48:00-CME-001")

    assert (event.speed_km_s, event.half_angle_deg, event.cme_type) == (None, None, None)
    assert (event.analysis_feature_code, event.analysis_submission_time) == (None, None)


@pytest.mark.parametrize("cme_type", ["S", "C", "O", "R", "ER"])
def test_type_is_kept_exactly_as_donki_sends_it(monkeypatch, cme_type):
    event = fetch_one(monkeypatch, synthetic_cme([make(1, type=cme_type)]))

    assert event.cme_type == cme_type


def test_numeric_speed_and_half_angle_become_floats(monkeypatch):
    event = fetch_one(monkeypatch, synthetic_cme([make(1, speed=500, halfAngle=30)]))

    assert event.speed_km_s == 500.0 and isinstance(event.speed_km_s, float)
    assert event.half_angle_deg == 30.0 and isinstance(event.half_angle_deg, float)


def test_null_speed_and_half_angle_stay_none_without_warning(monkeypatch, caplog):
    with caplog.at_level(logging.WARNING):
        event = fetch_one(monkeypatch, synthetic_cme([make(1, speed=None, halfAngle=None)]))

    assert (event.speed_km_s, event.half_angle_deg) == (None, None)
    assert event.analysis_feature_code == "LE"
    assert caplog.records == []


@pytest.mark.parametrize("field, attribute", [("speed", "speed_km_s"), ("halfAngle", "half_angle_deg")])
def test_non_numeric_measurement_becomes_none_with_warning(monkeypatch, caplog, field, attribute):
    with caplog.at_level(logging.WARNING):
        event = fetch_one(monkeypatch, synthetic_cme([make(1, **{field: "fast"})]))

    assert getattr(event, attribute) is None
    assert any(r.levelno == logging.WARNING for r in caplog.records)


@pytest.mark.parametrize("field, value, attribute", [
    ("type", "TOOLONG", "cme_type"),
    ("type", 5, "cme_type"),
    ("featureCode", "TOOLONG", "analysis_feature_code"),
    ("featureCode", 5, "analysis_feature_code"),
])
def test_oversized_or_non_string_codes_become_none_with_warning(monkeypatch, caplog, field,
                                                                value, attribute):
    with caplog.at_level(logging.WARNING):
        event = fetch_one(monkeypatch, synthetic_cme([make(1, **{field: value})]))

    assert getattr(event, attribute) is None
    assert any(r.levelno == logging.WARNING for r in caplog.records)


def test_four_character_feature_code_is_kept(monkeypatch):
    event = fetch_one(monkeypatch, synthetic_cme([make(1, featureCode="CCOR")]))

    assert event.analysis_feature_code == "CCOR"
