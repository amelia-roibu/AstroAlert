# citirea unui eveniment dupa id si abonamentele potrivite lui, pe o baza temporara
from datetime import date
from itertools import product
from pathlib import Path

import pytest
from sqlalchemy import event as sqlalchemy_event
from sqlalchemy import insert, select, text
from sqlalchemy.orm import sessionmaker

from app.models import (AstronomicalEvent, CmeDetail, EclipseDetail, MeteorShowerDetail, NeoApproach,
                        SolarFlareDetail)
from app.schemas.eclipse import EclipseEvent
from app.services import persistence
from app.services.matching import find_matching_subscriptions, matches
from app.services.nasa_eclipses import parse_nasa_eclipses
from app.services.persistence import (EventDetailsMissingError, EventNotFoundError, UnknownEventTypeError,
                                      get_event_from_db)
from matching_helpers import DAY, EVENTS, cme, eclipse, flare, neo, shower, subscription
from subscription_helpers import ADMIN, ANA, BEN, CRITERIA, TYPES, add, api, engine, rows, sqlite_timeout  # noqa: F401

PERSIST = {"NEO": persistence.persist_neo_events, "ECLIPSE": persistence.persist_eclipse_events,
           "METEOR_SHOWER": persistence.persist_meteor_shower_events,
           "SOLAR_FLARE": persistence.persist_solar_flare_events, "CME": persistence.persist_cme_events}
DETAILS = {"NEO": NeoApproach, "SOLAR_ECLIPSE": EclipseDetail, "LUNAR_ECLIPSE": EclipseDetail,
           "METEOR_SHOWER": MeteorShowerDetail, "SOLAR_FLARE": SolarFlareDetail, "CME": CmeDetail}


@pytest.fixture
def db(engine):
    with sessionmaker(bind=engine, autoflush=False, autocommit=False)() as session:
        yield session


@pytest.fixture
def save(db):
    # salveaza evenimentele ca importul si intoarce id-urile lor din astronomical_events
    def save_events(kind: str, *events) -> list[int]:
        return list(PERSIST[kind](db, list(events)).new_event_ids)
    return save_events


def found(db, event_id: int) -> list[int]:
    return [item.id for item in find_matching_subscriptions(db, event_id)]


# --- citirea dupa id ---

@pytest.mark.parametrize("event_type", EVENTS)
def test_event_read_by_id_equals_the_imported_and_the_listed_event(db, save, event_type):
    event, kind = EVENTS[event_type]
    assert None not in event.model_dump().values()
    [event_id] = save(kind, event)
    db.expire_all()
    listed = {"NEO": lambda: persistence.get_neo_events_from_db(db, DAY, DAY),
              "SOLAR_ECLIPSE": lambda: persistence.get_eclipse_events_from_db(db, "solar", 2026),
              "LUNAR_ECLIPSE": lambda: persistence.get_eclipse_events_from_db(db, "lunar", 2026),
              "METEOR_SHOWER": lambda: persistence.get_meteor_shower_events_from_db(db, 2026),
              "SOLAR_FLARE": lambda: persistence.get_solar_flare_events_from_db(db, DAY, DAY),
              "CME": lambda: persistence.get_cme_events_from_db(db, DAY, DAY)}[event_type]()
    assert [get_event_from_db(db, event_id)] == listed == [event]


def test_event_changed_by_another_session_is_read_again(db, engine, save):
    [event_id] = save("NEO", neo())
    kept = db.get(AstronomicalEvent, event_id)
    assert kept.name == "Asteroid 1"
    with engine.begin() as connection:
        connection.execute(text("UPDATE astronomical_events SET name = 'Renamed'"))
    assert get_event_from_db(db, event_id).name == "Renamed"


# --- erori explicite, nu o lista goala ---

READERS = pytest.mark.parametrize("read", [get_event_from_db, find_matching_subscriptions])


@READERS
def test_missing_event_is_an_error(db, add, read):
    add(event_type="NEO")
    with pytest.raises(EventNotFoundError, match="999"):
        read(db, 999)


@READERS
@pytest.mark.parametrize("event_type", EVENTS)
def test_event_without_details_is_an_error(db, save, add, read, event_type):
    event, kind = EVENTS[event_type]
    [event_id] = save(kind, event)
    add(event_type=kind)
    db.execute(text(f"DELETE FROM {DETAILS[event_type].__tablename__}"))
    db.commit()
    with pytest.raises(EventDetailsMissingError, match=event_type):
        read(db, event_id)


@READERS
@pytest.mark.parametrize("event_type", ["COMET", "ECLIPSE", "neo", ""])
def test_unknown_event_type_is_an_error(db, add, read, event_type):
    # ECLIPSE este tip de abonament, nu de eveniment
    for kind in TYPES:
        add(event_type=kind)
    event_id = db.execute(insert(AstronomicalEvent).values(
        event_type=event_type, external_id="x", name="x", source="x",
        start_date=text("'2026-12-05 00:00:00.000000'"))).inserted_primary_key[0]
    db.commit()
    with pytest.raises(UnknownEventTypeError):
        read(db, event_id)


# --- interogarea ---

@pytest.mark.parametrize("event_type", EVENTS)
def test_only_active_subscriptions_of_the_event_type_are_found(db, save, add, event_type):
    event, kind = EVENTS[event_type]
    [event_id] = save(kind, event)
    by_kind = {name: add(event_type=name) for name in TYPES}
    add(event_type=kind, is_active=False)
    assert found(db, event_id) == by_kind[kind]


def test_subscriptions_of_all_users_are_found_in_id_order(db, save, add):
    [event_id] = save("NEO", neo())
    ids = [add(user, "NEO")[0] for user in (BEN, ANA, ADMIN, BEN)]
    assert found(db, event_id) == sorted(ids) == ids


def test_no_matching_subscription_is_an_empty_list(db, save, add):
    [event_id] = save("NEO", neo())
    assert found(db, event_id) == []
    add(event_type="NEO", max_distance_km=999_999.0)
    assert found(db, event_id) == []


def test_criteria_are_applied_to_the_stored_event(db, save, add):
    # doar primul abonament din fiecare pereche se potriveste
    cases = [("NEO", neo(), {"max_distance_km": 1_000_000.0}, {"max_distance_km": 999_999.0}),
             ("ECLIPSE", eclipse(eclipse_type="lunar"), {"eclipse_type": "lunar"}, {"eclipse_type": "solar"}),
             ("METEOR_SHOWER", shower(), {"min_zhr": 100}, {"min_zhr": 101}),
             ("SOLAR_FLARE", flare(class_type="M10.0"), {"min_flare_class": "X1"}, {"min_flare_class": "X1.1"}),
             ("CME", cme(speed_km_s=None), {}, {"min_cme_speed_km_s": 0.0})]
    for kind, event, good, bad in cases:
        [event_id] = save(kind, event)
        [expected] = add(event_type=kind, **good)
        add(event_type=kind, **bad)
        assert found(db, event_id) == [expected], kind


def test_real_eclipse_from_the_nasa_catalog_matches(db, save, add):
    # randul din pagina NASA salvata (provenance.json), prin parserul real
    page = Path(__file__).parent / "fixtures" / "eclipses" / "SEdecade2021.html"
    [event] = [item for item in parse_nasa_eclipses(page.read_text(encoding="utf-8"), "solar")
               if item["event_date"] == date(2026, 8, 12)]
    [event_id] = save("ECLIPSE", EclipseEvent(**event))
    [expected] = add(event_type="ECLIPSE", eclipse_type="solar", eclipse_subtype="total",
                     visibility_region="europe", min_magnitude=1.039)
    add(event_type="ECLIPSE", min_magnitude=1.04)
    add(event_type="ECLIPSE", visibility_region="Australia")
    assert found(db, event_id) == [expected]


def test_current_values_are_used_after_an_update(db, save, add):
    [event_id] = save("CME", cme(speed_km_s=None))
    [expected] = add(event_type="CME", min_cme_speed_km_s=800.0)
    assert found(db, event_id) == []
    save("CME", cme(speed_km_s=800.0))
    assert found(db, event_id) == [expected]


@pytest.mark.parametrize("change", [
    "UPDATE subscriptions SET min_diameter_km = 0.6",
    "UPDATE asteroids SET diameter_km = 0.4",
    "UPDATE neo_approaches SET miss_distance_km = 1000001"])
def test_changes_from_another_session_are_seen(db, engine, save, add, change):
    # apelantul pastreaza obiectele si sesiunea, ca un proces care trateaza mai multe evenimente
    [event_id] = save("NEO", neo())
    add(event_type="NEO", min_diameter_km=0.5, max_distance_km=1_000_000.0)
    kept = [find_matching_subscriptions(db, event_id), db.get(NeoApproach, event_id).asteroid]
    assert len(kept[0]) == 1
    db.commit()
    kept += [find_matching_subscriptions(db, event_id), db.get(NeoApproach, event_id)]
    assert kept[1].diameter_km == 0.5
    with engine.begin() as connection:
        connection.execute(text(change))
    assert found(db, event_id) == []


@pytest.mark.parametrize("event_type", EVENTS)
def test_sql_selects_only_active_subscriptions_of_the_type(db, engine, save, event_type):
    # altfel s-ar incarca toate abonamentele, iar rezultatul ar fi tot corect
    event, kind = EVENTS[event_type]
    [event_id] = save(kind, event)
    queries = []
    sqlalchemy_event.listen(engine, "before_cursor_execute",
                            lambda conn, cursor, statement, parameters, *_: queries.append((statement, parameters)))
    find_matching_subscriptions(db, event_id)
    [(statement, parameters)] = [item for item in queries if "FROM subscriptions" in item[0]]
    where = statement.split("WHERE")[1]
    assert "subscriptions.event_type = ?" in where and "subscriptions.is_active = 1" in where
    assert parameters == (kind,)


def test_matching_writes_nothing(db, engine, save, add, rows):
    [event_id] = save("NEO", neo())
    add(event_type="NEO")
    before = rows()
    statements = []
    sqlalchemy_event.listen(engine, "before_cursor_execute",
                            lambda conn, cursor, statement, *_: statements.append(statement))
    assert found(db, event_id)
    assert statements and all(statement.startswith("SELECT") for statement in statements)
    assert not (db.new or db.dirty or db.deleted)
    assert rows() == before


# --- paritatea cu API-ul: aceleasi evenimente si praguri, prin endpoint-urile reale ---

PARITY_EVENTS = {
    "NEO": [neo(number, is_potentially_hazardous=hazardous, miss_distance_km=distance, estimated_diameter_km=diameter)
            for number, (hazardous, distance, diameter) in enumerate(
                product([True, False], [999_999.0, 1_000_000.0, 1_000_001.0], [0.09, 0.1, 0.11]), start=10)],
    "ECLIPSE": [eclipse(number, eclipse_type=kind, eclipse_subtype=subtype, magnitude=magnitude, visibility_regions=region)
                for number, (kind, subtype, magnitude, region) in enumerate(
                    [("solar", "total", 1.0, "n Europe, Asia"), ("solar", "total", 0.999, "Asia"),
                     ("solar", "annular", 1.0, "EUROPE"), ("solar", "partial", 0.0, None),
                     ("lunar", "total", 1.0, "e Asia, Europe"), ("lunar", "total", 1.001, "Africa"),
                     ("lunar", "penumbral", -0.5, "Europe"), ("lunar", "partial", None, "Asia")], start=1)],
    "METEOR_SHOWER": [shower(number, zhr=zhr) for number, zhr in enumerate([0, 49, 50, 51, 150], start=1)],
    "SOLAR_FLARE": [flare(number, class_type) for number, class_type in enumerate(
        ["C9.9", "M1.0", "M1.5", "M9.9", "M10.0", "X1.0", "X8.7"], start=1)],
    "CME": [cme(number, speed) for number, speed in enumerate([None, 0.0, 799.9, 800.0, 800.1], start=1)]}

PARITY_CRITERIA = {
    "NEO": [{"hazardous_only": hazardous, "max_distance_km": distance, "min_diameter_km": diameter}
            for hazardous, distance, diameter in product([None, False, True], [None, 1_000_000.0], [None, 0.1])],
    "ECLIPSE": [{"eclipse_type": kind, "eclipse_subtype": subtype, "min_magnitude": magnitude, "visibility_region": region}
                for kind, subtype, magnitude, region in product(
                    [None, "solar", "lunar"], [None, "total", "annular", "penumbral"], [None, -0.5, 0.0, 1.0],
                    [None, "europe", "ASIA"])
                # combinatiile pe care nici API-ul, nici abonamentele nu le accepta
                if (kind, subtype) not in {("lunar", "annular"), ("solar", "penumbral")}],
    "METEOR_SHOWER": [{"min_zhr": value} for value in (None, 0, 50, 51)],
    "SOLAR_FLARE": [{"min_flare_class": value} for value in (None, "M", "M1.5", "M10", "X", "X1.1")],
    "CME": [{"min_cme_speed_km_s": value} for value in (None, 0.0, 800.0)]}

# criteriul abonamentului -> parametrul API, unde numele difera
API_NAMES = {"min_flare_class": "min_class", "min_cme_speed_km_s": "min_speed_km_s"}
DAY_RANGE = {"start_date": str(DAY), "end_date": str(DAY)}


def from_api(client, kind: str, criteria: dict) -> set[str]:
    params = {API_NAMES.get(name, name): value for name, value in criteria.items() if value is not None}
    if kind == "ECLIPSE":
        chosen, subtype = params.pop("eclipse_type", None), params.get("eclipse_subtype")
        # fara tip, abonamentul acopera ambele cataloage; un subtip exista uneori doar intr-unul
        only = {"annular": "solar", "penumbral": "lunar"}.get(subtype)
        requests = [(f"/api/eclipses/{name}", params | {"year": 2026}) for name in ("solar", "lunar")
                    if chosen in (None, name) and only in (None, name)]
    elif kind == "METEOR_SHOWER":
        requests = [("/api/meteor-showers", params | {"year": 2026})]
    else:
        url = {"NEO": "/api/neo", "SOLAR_FLARE": "/api/solar-flares", "CME": "/api/cmes"}[kind]
        requests = [(url, params | DAY_RANGE)]
    ids = set()
    for url, query in requests:
        response = client.get(url, params=query)
        assert response.status_code == 200, response.text
        ids |= {item["id"] for item in response.json()["events"]}
    return ids


def test_parity_covers_every_criterion_of_every_type():
    assert {kind: set(cases[0]) for kind, cases in PARITY_CRITERIA.items()} == {
        kind: set(criteria) for kind, criteria in CRITERIA.items()}


@pytest.mark.parametrize("kind", TYPES)
def test_matching_agrees_with_the_api_filters(db, api, save, add, kind):
    save(kind, *PARITY_EVENTS[kind])
    stored = {event_id: get_event_from_db(db, event_id) for event_id in db.scalars(select(AstronomicalEvent.id))}
    assert len(stored) == len(PARITY_EVENTS[kind])
    criteria_by_id = {add(event_type=kind, **criteria)[0]: criteria for criteria in PARITY_CRITERIA[kind]}

    # prin interogare: pentru fiecare eveniment, abonamentele gasite
    matched = {subscription_id: set() for subscription_id in criteria_by_id}
    for event_id, event in stored.items():
        for subscription_id in found(db, event_id):
            matched[subscription_id].add(event.id)

    client = api()
    results = set()
    for subscription_id, criteria in criteria_by_id.items():
        expected = from_api(client, kind, criteria)
        assert matched[subscription_id] == expected, criteria
        assert {event.id for event in stored.values()
                if matches(subscription(kind, **criteria), event)} == expected, criteria
        results.add(frozenset(expected))
    # pragurile chiar separa evenimentele, altfel paritatea nu ar dovedi nimic
    assert len(results) > 1
