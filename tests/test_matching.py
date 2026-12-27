# regulile de potrivire, fara baza de date
import pytest

from app.models.subscription import SubscriptionEventType
from app.services.matching import matches
from matching_helpers import EVENTS, cme, eclipse, flare, neo, shower, subscription


@pytest.mark.parametrize("criteria, values, expected", [
    ({"hazardous_only": True}, {"is_potentially_hazardous": True}, True),
    ({"hazardous_only": True}, {"is_potentially_hazardous": False}, False),
    # false inseamna nesetat, nu "doar cele nepericuloase"
    ({"hazardous_only": False}, {"is_potentially_hazardous": True}, True),
    ({"hazardous_only": False}, {"is_potentially_hazardous": False}, True),
    ({"max_distance_km": 1_000_000.0}, {"miss_distance_km": 999_999.9}, True),
    ({"max_distance_km": 1_000_000.0}, {"miss_distance_km": 1_000_000.0}, True),
    ({"max_distance_km": 1_000_000.0}, {"miss_distance_km": 1_000_000.1}, False),
    ({"min_diameter_km": 0.5}, {"estimated_diameter_km": 0.499}, False),
    ({"min_diameter_km": 0.5}, {"estimated_diameter_km": 0.5}, True),
    ({"min_diameter_km": 0.5}, {"estimated_diameter_km": 0.501}, True),
])
def test_neo_criteria(criteria, values, expected):
    assert matches(subscription("NEO", **criteria), neo(**values)) is expected


@pytest.mark.parametrize("wrong", [{"is_potentially_hazardous": False}, {"miss_distance_km": 2_000_001.0},
                                   {"estimated_diameter_km": 0.09}])
def test_every_neo_criterion_must_hold(wrong):
    rule = subscription("NEO", hazardous_only=True, max_distance_km=2_000_000.0, min_diameter_km=0.1)
    good = {"is_potentially_hazardous": True, "miss_distance_km": 2_000_000.0, "estimated_diameter_km": 0.1}
    assert matches(rule, neo(**good)) is True
    assert matches(rule, neo(**{**good, **wrong})) is False


@pytest.mark.parametrize("criteria, eclipse_type, values, expected", [
    ({"eclipse_type": "solar"}, "solar", {}, True),
    ({"eclipse_type": "solar"}, "lunar", {}, False),
    ({"eclipse_type": "lunar"}, "lunar", {}, True),
    ({"eclipse_type": "lunar"}, "solar", {}, False),
    # fara tip, "total" acopera ambele eclipse
    ({"eclipse_subtype": "total"}, "solar", {}, True),
    ({"eclipse_subtype": "total"}, "lunar", {}, True),
    ({"eclipse_subtype": "total"}, "solar", {"eclipse_subtype": "Total"}, True),
    ({"eclipse_subtype": "partial"}, "solar", {}, False),
    ({"min_magnitude": 1.0}, "solar", {"magnitude": 0.999}, False),
    ({"min_magnitude": 1.0}, "solar", {"magnitude": 1.0}, True),
    ({"min_magnitude": 1.0}, "solar", {"magnitude": 1.001}, True),
    # eclipsele penumbrale au magnitudini negative, iar 0 este un prag real
    ({"min_magnitude": -0.5}, "lunar", {"magnitude": -0.501}, False),
    ({"min_magnitude": -0.5}, "lunar", {"magnitude": -0.5}, True),
    ({"min_magnitude": 0.0}, "lunar", {"magnitude": -0.001}, False),
    ({"min_magnitude": 0.0}, "lunar", {"magnitude": 0.0}, True),
    ({"min_magnitude": -5.0}, "lunar", {"magnitude": None}, False),
    ({}, "lunar", {"magnitude": None, "visibility_regions": None}, True),
    # subsir, fara diferenta intre litere mari si mici
    ({"visibility_region": "EUROPE"}, "solar", {}, True),
    ({"visibility_region": "asia"}, "solar", {}, True),
    ({"visibility_region": "e Asia, Aus"}, "solar", {}, True),
    ({"visibility_region": "Africa"}, "solar", {}, False),
    ({"visibility_region": "Asia"}, "solar", {"visibility_regions": None}, False),
])
def test_eclipse_criteria(criteria, eclipse_type, values, expected):
    assert matches(subscription("ECLIPSE", **criteria), eclipse(eclipse_type=eclipse_type, **values)) is expected


@pytest.mark.parametrize("wrong", [{"eclipse_type": "lunar"}, {"eclipse_subtype": "annular"},
                                   {"magnitude": 0.89}, {"visibility_regions": "Africa"}])
def test_every_eclipse_criterion_must_hold(wrong):
    rule = subscription("ECLIPSE", eclipse_type="solar", eclipse_subtype="total", min_magnitude=0.9,
                        visibility_region="europe")
    assert matches(rule, eclipse()) is True
    assert matches(rule, eclipse(**wrong)) is False


@pytest.mark.parametrize("min_zhr, zhr, expected", [
    (100, 99, False), (100, 100, True), (100, 101, True), (0, 0, True), (1, 0, False), (None, 0, True)])
def test_meteor_shower_criteria(min_zhr, zhr, expected):
    assert matches(subscription("METEOR_SHOWER", min_zhr=min_zhr), shower(zhr=zhr)) is expected


@pytest.mark.parametrize("min_flare_class, class_type, expected", [
    ("M1.5", "M1.4", False), ("M1.5", "M1.5", True), ("M1.5", "M1.6", True),
    ("M", "M1.0", True), ("M", "C9.9", False), ("M9", "X1.0", True),
    # comparatie dupa flux: M10 = X1
    ("X", "M10.0", True), ("X1", "M9.9", False), ("M10", "X1.0", True), ("X1.1", "M10.0", False),
    (None, "A1.0", True)])
def test_solar_flare_criteria(min_flare_class, class_type, expected):
    assert matches(subscription("SOLAR_FLARE", min_flare_class=min_flare_class),
                   flare(class_type=class_type)) is expected


@pytest.mark.parametrize("min_speed, speed, expected", [
    (800.0, 799.9, False), (800.0, 800.0, True), (800.0, 800.1, True), (0.0, 0.0, True),
    # viteza necunoscuta: se potriveste doar fara prag, iar 0 este un prag
    (None, None, True), (800.0, None, False), (0.0, None, False)])
def test_cme_criteria(min_speed, speed, expected):
    assert matches(subscription("CME", min_cme_speed_km_s=min_speed), cme(speed_km_s=speed)) is expected


@pytest.mark.parametrize("event_type", EVENTS)
@pytest.mark.parametrize("subscribed", [item.value for item in SubscriptionEventType])
def test_without_criteria_only_the_event_type_counts(event_type, subscribed):
    event, covered_by = EVENTS[event_type]
    assert matches(subscription(subscribed), event) is (subscribed == covered_by)
