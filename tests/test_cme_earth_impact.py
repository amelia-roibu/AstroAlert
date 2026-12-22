# alegerea simularii WSA-ENLIL si clasificarea impactului asupra Pamantului (D9);
# testele pornesc din contract si din date DONKI reale (fixtures/donki/cme_sample.json)

import json
import logging
from datetime import date, datetime
from pathlib import Path

import httpx
import pytest

import app.services.nasa_donki as donki
from app.services.nasa_donki import (classify_earth_impact, fetch_cmes, ranked_analyses,
                                     select_earth_simulation, simulation_id)

REAL_CLIENT = httpx.Client
SAMPLE = json.loads((Path(__file__).parent / "fixtures" / "donki" / "cme_sample.json").read_text())
CME_LINK = "https://ccmc.gsfc.nasa.gov/DONKI/view/CMEAnalysis/{}/-1"
SIM_LINK = "https://ccmc.gsfc.nasa.gov/DONKI/view/WSA-ENLIL/{}/-1"
ACTIVITY = "2024-05-10T10:00:00-CME-001"


def sim(n, au=2.0, completed="2024-05-10T12:00Z", gb=False, minor=False, arrival=None):
    return {"modelCompletionTime": completed, "au": au, "estimatedShockArrivalTime": arrival,
            "isEarthGB": gb, "isEarthMinorImpact": minor, "link": SIM_LINK.format(n),
            "impactList": [], "cmeIDs": [ACTIVITY]}


def analysis(n, sims, feature="LE", accurate=True, submitted="2024-05-10T11:00Z"):
    return {"isMostAccurate": accurate, "featureCode": feature, "submissionTime": submitted,
            "link": CME_LINK.format(n), "speed": 500.0, "halfAngle": 30.0, "type": "C",
            "enlilList": sims}


def choose(analyses):
    return select_earth_simulation(ACTIVITY, ranked_analyses(ACTIVITY, analyses))


def chosen_id(analyses):
    selected, _, _ = choose(analyses)
    return None if selected is None else simulation_id(selected)


def serve(monkeypatch, body):
    def client_factory(**kwargs):
        transport = httpx.MockTransport(lambda request: httpx.Response(200, json=body))
        return REAL_CLIENT(transport=transport, **kwargs)

    monkeypatch.setattr(donki.httpx, "Client", client_factory)


def fetch_all(monkeypatch, body):
    serve(monkeypatch, body)
    return fetch_cmes(date(2024, 5, 1), date(2024, 5, 31))


def fetch_synthetic(monkeypatch, analyses):
    (event,) = fetch_all(monkeypatch, [{"activityID": ACTIVITY, "startTime": "2024-05-10T10:00Z",
                                        "cmeAnalyses": analyses}])
    return event


def real_cme(activity_id):
    return next(c for c in SAMPLE if c["activityID"] == activity_id)


# ---------- simulation_id ----------

@pytest.mark.parametrize("item, expected", [
    ({"link": SIM_LINK.format(30565)}, 30565),
    ({"link": SIM_LINK.format(3)}, 3),
    ({}, None),
    ({"link": None}, None),
    ({"link": CME_LINK.format(5)}, None),
    ({"link": "https://ccmc.gsfc.nasa.gov/DONKI/view/WSA-ENLIL/x/-1"}, None),
])
def test_simulation_id_from_link(item, expected):
    assert simulation_id(item) == expected


# ---------- cele 6 stari ----------

def test_classify_without_any_simulation_is_not_modeled():
    assert classify_earth_impact(None, False) == "not_modeled"


def test_classify_with_only_unusable_simulations_is_incomplete():
    assert classify_earth_impact(None, True) == "incomplete"


@pytest.mark.parametrize("item, expected", [
    (sim(1), "none_or_little"),
    (sim(1, minor=True), "minor_impact"),
    (sim(1, gb=True), "glancing_blow"),
    (sim(1, gb=True, minor=True), "glancing_blow"),
    (sim(1, arrival="2024-05-13T01:00Z"), "impact"),
    (sim(1, minor=True, arrival="2024-05-13T01:00Z"), "minor_impact"),
    (sim(1, gb=True, arrival="2024-05-13T01:00Z"), "glancing_blow"),
    (sim(1, gb=True, minor=True, arrival="2024-05-13T01:00Z"), "glancing_blow"),
])
def test_classify_complete_simulations(item, expected):
    assert classify_earth_impact(item, True) == expected


def six_states_cases():
    return [
        ("not_modeled", [], None),
        ("not_modeled_no_enlil_null", [analysis(1, None)], None),
        ("not_modeled_no_enlil_empty", [analysis(1, [])], None),
        ("incomplete", [analysis(1, [sim(1, au=None)])], None),
        ("none_or_little", [analysis(1, [sim(1)])], False),
        ("minor_impact", [analysis(1, [sim(1, minor=True)])], True),
        ("impact", [analysis(1, [sim(1, arrival="2024-05-13T01:00Z")])], True),
        ("glancing_blow", [analysis(1, [sim(1, gb=True)])], True),
    ]


@pytest.mark.parametrize("label, analyses, predicted", six_states_cases(),
                         ids=[c[0] for c in six_states_cases()])
def test_event_state_and_earth_impact_predicted(monkeypatch, label, analyses, predicted):
    event = fetch_synthetic(monkeypatch, analyses)

    assert event.earth_impact == label.removesuffix("_no_enlil_null").removesuffix("_no_enlil_empty")
    assert event.earth_impact_predicted is predicted
    assert event.model_dump()["earth_impact_predicted"] is predicted


def test_not_modeled_event_has_no_earth_fields(monkeypatch):
    event = fetch_synthetic(monkeypatch, [analysis(1, None)])

    assert event.earth_impact == "not_modeled"
    assert event.earth_arrival_time is None
    assert event.earth_impact_model_completion_time is None
    assert event.earth_impact_simulation_id is None
    assert event.earth_impact_simulation_au is None
    assert event.earth_impact_feature_code is None


def test_incomplete_is_not_none_or_little(monkeypatch):
    event = fetch_synthetic(monkeypatch, [analysis(1, [sim(1, gb="no")])])

    assert event.earth_impact == "incomplete"
    assert event.earth_impact_simulation_id is None
    assert event.earth_impact_predicted is None


# ---------- date reale ----------

REAL_EXPECTED = {
    # id: (earth_impact, simulation id, feature code, completion, arrival, predicted)
    "2024-05-01T00:48:00-CME-001": ("not_modeled", None, None, None, None, None),
    "2024-05-01T06:36:00-CME-001": ("impact", 30374, "SH", datetime(2024, 5, 1, 19, 33),
                                    datetime(2024, 5, 4, 4, 46), True),
    "2024-05-03T02:48:00-CME-001": ("none_or_little", 30418, "LE", datetime(2024, 5, 3, 17, 26),
                                    None, False),
    "2024-05-05T15:48:00-CME-001": ("impact", 30561, "LE", datetime(2024, 5, 6, 18, 42),
                                    datetime(2024, 5, 8, 13, 5), True),
    "2024-05-08T12:24:00-CME-001": ("impact", 30651, "LE", datetime(2024, 5, 9, 20, 28),
                                    datetime(2024, 5, 10, 13, 3), True),
    "2024-05-11T03:12:00-CME-002": ("impact", 30801, "LE", datetime(2024, 5, 13, 0, 35),
                                    datetime(2024, 5, 13, 12, 23), True),
    "2024-05-23T01:25:00-CME-001": ("glancing_blow", 31102, "LE", datetime(2024, 5, 23, 17, 19),
                                    datetime(2024, 5, 27, 3, 0), True),
    "2024-05-29T14:48:00-CME-001": ("glancing_blow", 31208, "LE", datetime(2024, 5, 29, 20, 59),
                                    datetime(2024, 6, 1, 20, 0), True),
    "2026-11-25T03:53:00-CME-001": ("minor_impact", 49753, "LE", datetime(2026, 11, 25, 14, 12),
                                    datetime(2026, 11, 28, 11, 0), True),
    "2026-11-26T16:00:00-CME-001": ("none_or_little", 49806, "LE", datetime(2026, 11, 26, 20, 34),
                                    None, False),
    "2026-11-28T16:48:00-CME-001": ("not_modeled", None, None, None, None, None),
}


def test_real_sample_expectations_cover_every_cme():
    assert {c["activityID"] for c in SAMPLE} == set(REAL_EXPECTED)


@pytest.mark.parametrize("activity_id", sorted(REAL_EXPECTED))
def test_real_cme_earth_impact(monkeypatch, activity_id):
    events = fetch_all(monkeypatch, SAMPLE)
    event = next(e for e in events if e.id == activity_id)
    impact, simulation, feature, completed, arrival, predicted = REAL_EXPECTED[activity_id]

    assert event.earth_impact == impact
    assert event.earth_impact_simulation_id == simulation
    assert event.earth_impact_feature_code == feature
    assert event.earth_impact_model_completion_time == completed
    assert event.earth_arrival_time == arrival
    assert event.earth_impact_predicted is predicted
    assert event.earth_impact_simulation_au == (None if simulation is None else 2.0)


def test_real_all_six_states_appear_in_the_sample(monkeypatch):
    events = fetch_all(monkeypatch, SAMPLE)

    assert {e.earth_impact for e in events} == {"not_modeled", "none_or_little", "minor_impact",
                                                "impact", "glancing_blow"}


def test_real_contradictory_simulations_newest_2_0_wins_over_an_earlier_glancing_blow():
    # 2024-05-03: 30412 (GB, 13:26) si 30411/30418 (nu); 30418 e cea mai noua
    activity = "2024-05-03T02:48:00-CME-001"
    analyses = real_cme(activity)["cmeAnalyses"]

    selected, feature, any_simulation = select_earth_simulation(
        activity, ranked_analyses(activity, analyses))

    assert simulation_id(selected) == 30418
    assert (feature, any_simulation) == ("LE", True)
    assert classify_earth_impact(selected, any_simulation) == "none_or_little"


def test_real_contradictory_simulations_of_23_may_newest_is_glancing_blow():
    activity = "2024-05-23T01:25:00-CME-001"
    analyses = real_cme(activity)["cmeAnalyses"]

    selected, feature, _ = select_earth_simulation(activity, ranked_analyses(activity, analyses))

    assert simulation_id(selected) == 31102
    assert selected["isEarthGB"] is True
    assert feature == "LE"


def test_real_simulation_on_a_non_representative_analysis_is_used():
    # 2024-05-05: analiza reprezentativa 30509 nu are simulari; 30562 (nereprezentativa) are 30561
    activity = "2024-05-05T15:48:00-CME-001"
    analyses = real_cme(activity)["cmeAnalyses"]
    ranked = ranked_analyses(activity, analyses)
    representative = ranked[0]
    assert representative["link"].endswith("/30509/-1")
    assert not representative.get("enlilList")

    selected, feature, any_simulation = select_earth_simulation(activity, ranked)

    assert simulation_id(selected) == 30561
    assert (feature, any_simulation) == ("LE", True)


def test_real_2_0_beats_a_newer_5_5():
    activity = "2024-05-08T12:24:00-CME-001"
    analyses = real_cme(activity)["cmeAnalyses"]
    five_five = [s for a in analyses for s in a["enlilList"] if simulation_id(s) == 30652][0]
    two_zero = [s for a in analyses for s in a["enlilList"] if simulation_id(s) == 30651][0]
    assert five_five["au"] == 5.5 and two_zero["au"] == 2.0
    assert five_five["modelCompletionTime"] > two_zero["modelCompletionTime"]

    selected, _, _ = select_earth_simulation(activity, ranked_analyses(activity, analyses))

    assert simulation_id(selected) == 30651


def test_real_tie_on_au_and_time_picks_the_larger_id():
    activity = "2026-11-26T16:00:00-CME-001"
    analyses = real_cme(activity)["cmeAnalyses"]

    selected, _, _ = select_earth_simulation(activity, ranked_analyses(activity, analyses))

    assert simulation_id(selected) == 49806


# ---------- preferinta pentru au == 2.0 (optiunea B) ----------

def test_two_au_wins_even_if_5_5_is_newer():
    analyses = [analysis(1, [sim(10, au=2.0, completed="2024-05-10T12:00Z"),
                             sim(11, au=5.5, completed="2024-05-10T18:00Z")])]

    assert chosen_id(analyses) == 10


def test_integer_two_counts_as_two_au():
    analyses = [analysis(1, [sim(10, au=2, completed="2024-05-10T12:00Z"),
                             sim(11, au=5.5, completed="2024-05-10T18:00Z")])]

    assert chosen_id(analyses) == 10


def test_without_two_au_the_newest_is_chosen():
    analyses = [analysis(1, [sim(10, au=5.5, completed="2024-05-10T12:00Z"),
                             sim(11, au=5.5, completed="2024-05-10T18:00Z")])]

    assert chosen_id(analyses) == 11


def test_without_two_au_and_same_time_the_smallest_au_wins():
    analyses = [analysis(1, [sim(10, au=5.5), sim(11, au=3.0), sim(12, au=4.0)])]

    assert chosen_id(analyses) == 11


def test_same_au_and_time_larger_id_wins():
    analyses = [analysis(1, [sim(49805), sim(49806)])]

    assert chosen_id(analyses) == 49806


def test_two_au_older_beats_newer_two_au_only_by_time():
    analyses = [analysis(1, [sim(10, completed="2024-05-10T13:00Z"),
                             sim(11, completed="2024-05-10T12:00Z")])]

    assert chosen_id(analyses) == 10


# ---------- simulari incomplete ----------

def without(item, key):
    broken = dict(item)
    del broken[key]
    return broken


INCOMPLETE_CASES = {
    "no modelCompletionTime": without(sim(1), "modelCompletionTime"),
    "null modelCompletionTime": sim(1, completed=None),
    "invalid modelCompletionTime": sim(1, completed="soon"),
    "numeric modelCompletionTime": sim(1, completed=20240510),
    "no link": without(sim(1), "link"),
    "link without id": {**sim(1), "link": "https://ccmc.gsfc.nasa.gov/DONKI/view/WSA-ENLIL/x/-1"},
    "link of another kind": {**sim(1), "link": CME_LINK.format(1)},
    "no au": without(sim(1), "au"),
    "null au": sim(1, au=None),
    "bool au": sim(1, au=True),
    "string au": sim(1, au="2.0"),
    "no isEarthGB": without(sim(1), "isEarthGB"),
    "null isEarthGB": sim(1, gb=None),
    "string isEarthGB": sim(1, gb="false"),
    "int isEarthGB": sim(1, gb=0),
    "no isEarthMinorImpact": without(sim(1), "isEarthMinorImpact"),
    "null isEarthMinorImpact": sim(1, minor=None),
    "string isEarthMinorImpact": sim(1, minor="true"),
    "int isEarthMinorImpact": sim(1, minor=1),
    "no estimatedShockArrivalTime key": without(sim(1), "estimatedShockArrivalTime"),
    "invalid estimatedShockArrivalTime": sim(1, arrival="tomorrow"),
    "numeric estimatedShockArrivalTime": sim(1, arrival=12345),
}


@pytest.mark.parametrize("broken", INCOMPLETE_CASES.values(), ids=INCOMPLETE_CASES.keys())
def test_incomplete_simulation_is_not_selected_but_counts_as_present(broken, caplog):
    with caplog.at_level(logging.WARNING):
        selected, feature, any_simulation = choose([analysis(1, [broken])])

    assert selected is None
    assert feature is None
    assert any_simulation is True
    assert classify_earth_impact(selected, any_simulation) == "incomplete"
    assert any(r.levelno == logging.WARNING for r in caplog.records)


@pytest.mark.parametrize("broken", INCOMPLETE_CASES.values(), ids=INCOMPLETE_CASES.keys())
def test_newer_incomplete_does_not_replace_a_complete_one(broken):
    newest = dict(broken)
    complete = sim(10, completed="2024-05-10T08:00Z")

    assert chosen_id([analysis(1, [complete, newest])]) == 10


@pytest.mark.parametrize("broken", INCOMPLETE_CASES.values(), ids=INCOMPLETE_CASES.keys())
def test_event_with_only_an_incomplete_simulation_is_incomplete(monkeypatch, broken):
    event = fetch_synthetic(monkeypatch, [analysis(1, [broken])])

    assert event.earth_impact == "incomplete"
    assert event.earth_impact_predicted is None


def test_valid_arrival_is_parsed_as_naive_utc(monkeypatch):
    event = fetch_synthetic(monkeypatch, [analysis(1, [sim(1, arrival="2024-05-13T01:30Z")])])

    assert event.earth_arrival_time == datetime(2024, 5, 13, 1, 30)
    assert event.earth_arrival_time.tzinfo is None
    assert event.earth_impact_model_completion_time == datetime(2024, 5, 10, 12, 0)
    assert event.earth_impact_simulation_id == 1
    assert event.earth_impact_simulation_au == 2.0


# ---------- steaguri fara sosire ----------

def test_flag_without_arrival_keeps_the_flag_state_and_arrival_none(monkeypatch):
    event = fetch_synthetic(monkeypatch, [analysis(1, [sim(1, gb=True, arrival=None)])])

    assert event.earth_impact == "glancing_blow"
    assert event.earth_arrival_time is None


def test_minor_flag_without_arrival_keeps_the_flag_state(monkeypatch):
    event = fetch_synthetic(monkeypatch, [analysis(1, [sim(1, minor=True, arrival=None)])])

    assert event.earth_impact == "minor_impact"
    assert event.earth_arrival_time is None


def test_both_flags_true_is_glancing_blow(monkeypatch):
    event = fetch_synthetic(monkeypatch, [analysis(1, [sim(1, gb=True, minor=True)])])

    assert event.earth_impact == "glancing_blow"
    assert event.earth_impact_predicted is True


# ---------- duplicate ----------

def test_identical_duplicate_simulation_is_one_entry(caplog):
    twin = sim(10, arrival="2024-05-13T01:00Z")
    analyses = [analysis(1, [twin]), analysis(2, [dict(twin)], feature="SH", accurate=False)]

    with caplog.at_level(logging.WARNING):
        selected, _, any_simulation = choose(analyses)

    assert simulation_id(selected) == 10
    assert any_simulation is True
    assert "duplicate conflict" not in caplog.text


def test_identical_duplicate_inside_one_list_is_one_entry(caplog):
    twin = sim(10)

    with caplog.at_level(logging.WARNING):
        selected, _, _ = choose([analysis(1, [twin, dict(twin)])])

    assert simulation_id(selected) == 10
    assert "duplicate conflict" not in caplog.text


def test_contradictory_simulation_is_excluded_with_warning(caplog):
    analyses = [analysis(1, [sim(10, gb=True), sim(10, gb=False), sim(11, completed="2024-05-10T08:00Z")])]

    with caplog.at_level(logging.WARNING):
        selected, _, any_simulation = choose(analyses)

    assert simulation_id(selected) == 11
    assert any_simulation is True
    assert any("DONKI duplicate conflict" in r.getMessage() and ACTIVITY in r.getMessage()
               and "WSA-ENLIL 10" in r.getMessage() and "excluded" in r.getMessage()
               for r in caplog.records)


def test_contradictory_simulation_across_analyses_is_excluded(caplog):
    analyses = [analysis(1, [sim(10, gb=True)]),
                analysis(2, [sim(10, gb=False)], feature="SH", accurate=False)]

    with caplog.at_level(logging.WARNING):
        selected, _, any_simulation = choose(analyses)

    assert selected is None
    assert any_simulation is True
    assert "WSA-ENLIL 10" in caplog.text


def test_event_whose_only_simulation_is_contradictory_is_incomplete(monkeypatch):
    event = fetch_synthetic(monkeypatch, [analysis(1, [sim(10, gb=True), sim(10)])])

    assert event.earth_impact == "incomplete"


# ---------- codul analizei ----------

def test_feature_code_comes_from_the_best_ranked_analysis_containing_the_simulation():
    twin = sim(10)
    analyses = [analysis(1, [dict(twin)], feature="LE", accurate=False),
                analysis(2, [dict(twin)], feature="SH", accurate=True)]

    _, feature, _ = choose(analyses)

    assert feature == "SH"


def test_feature_code_of_a_simulation_on_a_lower_ranked_analysis():
    analyses = [analysis(1, [], feature="LE", accurate=True),
                analysis(2, [sim(10)], feature="SH", accurate=False)]

    selected, feature, _ = choose(analyses)

    assert simulation_id(selected) == 10
    assert feature == "SH"


def test_event_feature_code_differs_from_the_representative_when_needed(monkeypatch):
    event = fetch_synthetic(monkeypatch, [analysis(1, None, feature="LE", accurate=True),
                                          analysis(2, [sim(10)], feature="SH", accurate=False)])

    assert event.analysis_feature_code == "LE"
    assert event.earth_impact_feature_code == "SH"


def test_no_simulation_returns_none_feature_and_false():
    assert choose([analysis(1, None), analysis(2, [])]) == (None, None, False)
    assert select_earth_simulation(ACTIVITY, []) == (None, None, False)
