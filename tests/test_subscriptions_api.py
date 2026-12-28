# /api/subscriptions in aplicatia reala: contractul de creare, citire, modificare si stergere,
# proprietarul si rolurile; valorile asteptate vin din contract, nu din implementare

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.auth.dependencies import get_token_validator
from app.main import app
from app.models import AstronomicalEvent
from app.services import persistence
from auth_helpers import MISSING, FakeJwks, jwk
from subscription_helpers import (ADMIN, ALL_CRITERIA, ANA, BEN, CRITERIA, MAX_ID, OBJECT_KEYS, REMINDERS,  # noqa: F401
                                  TRIGGERS, TYPES, URL, add, ana, api, assert_422, auth, engine, expected_object,
                                  rows, sqlite_timeout, user_times, without_metadata)
from test_outbox import cme_event, flare_event, neo_event
from test_meteor_persistence import make_events as meteor_events

NOT_FOUND = (404, {"detail": "Subscription not found"})
APPEARANCE = [name for name in TYPES if name not in REMINDERS]


def post_raw(client, body: str | bytes, method="POST", url=URL):
    content = body if isinstance(body, bytes) else body.encode("ascii")
    return client.request(method, url, content=content, headers={"Content-Type": "application/json"})


# --- crearea

@pytest.mark.parametrize("with_criteria", [False, True], ids=["minimal", "all criteria"])
@pytest.mark.parametrize("event_type", TYPES)
def test_create_every_type(ana, rows, event_type, with_criteria):
    criteria = CRITERIA[event_type] if with_criteria else {}
    before = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=1)
    response = ana.post(URL, json={"event_type": event_type, **criteria})
    after = datetime.now(UTC).replace(tzinfo=None) + timedelta(seconds=1)
    body = response.json()

    assert response.status_code == 201
    assert set(body) == OBJECT_KEYS
    assert without_metadata(body) == expected_object(event_type, **criteria)
    assert before <= datetime.fromisoformat(body["created_at"]) <= after
    assert before <= datetime.fromisoformat(body["updated_at"]) <= after

    assert response.headers["Location"] == f"{URL}/{body['id']}"
    read = ana.get(response.headers["Location"])
    assert (read.status_code, read.json()) == (200, body)
    [row] = rows()
    assert row["user_id"] == ANA
    assert without_metadata(row) == {"user_id": ANA, **expected_object(event_type, **criteria)}


@pytest.mark.parametrize("event_type, field, sent, stored", [
    ("NEO", "hazardous_only", True, True), ("NEO", "hazardous_only", False, False),
    ("NEO", "max_distance_km", 1e-9, 1e-9), ("NEO", "max_distance_km", 5, 5.0),
    ("NEO", "max_distance_km", 1e300, 1e300),
    ("NEO", "min_diameter_km", 1e-9, 1e-9), ("NEO", "min_diameter_km", 1, 1.0),
    ("SOLAR_FLARE", "min_flare_class", "m1.5", "M1.5"), ("SOLAR_FLARE", "min_flare_class", "X", "X"),
    ("SOLAR_FLARE", "min_flare_class", "x", "X"), ("SOLAR_FLARE", "min_flare_class", "a0.1", "A0.1"),
    ("SOLAR_FLARE", "min_flare_class", "B10", "B10"), ("SOLAR_FLARE", "min_flare_class", "C1.2345678", "C1.2345678"),
    ("CME", "min_cme_speed_km_s", 0, 0.0), ("CME", "min_cme_speed_km_s", 0.5, 0.5),
    ("ECLIPSE", "eclipse_type", "solar", "solar"), ("ECLIPSE", "eclipse_type", "lunar", "lunar"),
    ("ECLIPSE", "eclipse_subtype", "TOTAL", "total"), ("ECLIPSE", "eclipse_subtype", "Penumbral", "penumbral"),
    ("ECLIPSE", "visibility_region", "a", "a"), ("ECLIPSE", "visibility_region", "R" * 100, "R" * 100),
    ("ECLIPSE", "visibility_region", "North America", "North America"),
    ("ECLIPSE", "visibility_region", "Pacific \U0001F311", "Pacific \U0001F311"),
    ("ECLIPSE", "min_magnitude", -1.5, -1.5), ("ECLIPSE", "min_magnitude", 0, 0.0),
    ("ECLIPSE", "min_magnitude", 1e300, 1e300),
    ("METEOR_SHOWER", "min_zhr", 0, 0), ("METEOR_SHOWER", "min_zhr", MAX_ID, MAX_ID),
])
def test_valid_criteria_are_normalised_on_create_and_update(ana, rows, event_type, field, sent, stored):
    created = ana.post(URL, json={"event_type": event_type, field: sent})
    assert created.status_code == 201
    assert without_metadata(created.json()) == expected_object(event_type, **{field: stored})

    other = ana.post(URL, json={"event_type": event_type}).json()["id"]
    updated = ana.patch(f"{URL}/{other}", json={field: sent})
    assert updated.status_code == 200
    assert without_metadata(updated.json()) == expected_object(event_type, **{field: stored})
    assert [row[field] for row in rows()] == [stored, stored]


INVALID_CRITERIA = [
    *[("NEO", "hazardous_only", value) for value in (1, 0, 1.0, "true", "", [])],
    *[("NEO", field, value) for field in ("max_distance_km", "min_diameter_km")
      for value in (0, 0.0, -1e-9, "5", True, [1], {}, 10 ** 400)],
    *[("SOLAR_FLARE", "min_flare_class", value)
      for value in ("", "D1", "M0", "M0.0", "M1.", "M-1", " M1", "M1 ", "M1\n", "1.5", "C1.23456789", 5, True, ["M1"])],
    *[("CME", "min_cme_speed_km_s", value) for value in (-1e-9, -1, "5", False, [], 10 ** 400)],
    *[("ECLIPSE", "eclipse_type", value) for value in ("Solar", "LUNAR", "", "both", " solar", 1)],
    *[("ECLIPSE", "eclipse_subtype", value) for value in ("", "partially", " total", "total ", 1, True)],
    *[("ECLIPSE", "visibility_region", value)
      for value in ("", " ", " Europe", "Europe ", "\tEurope", "Europe\n", "R" * 101, 5, ["Europe"])],
    *[("ECLIPSE", "min_magnitude", value) for value in ("0.5", True, [], 10 ** 400, -10 ** 400)],
    *[("METEOR_SHOWER", "min_zhr", value)
      for value in (-1, MAX_ID + 1, 10 ** 30, 7.0, 7.5, "5", True, [5])],
]


@pytest.mark.parametrize("event_type, field, value", INVALID_CRITERIA,
                         ids=[f"{field}-{str(value)[:12]!a}-{type(value).__name__}" for _, field, value in INVALID_CRITERIA])
def test_invalid_criteria_are_rejected_on_create_and_update(ana, add, rows, event_type, field, value):
    [existing] = add(event_type=event_type, **{field: CRITERIA[event_type][field]})
    stored = rows()

    assert_422(ana.post(URL, json={"event_type": event_type, field: value}), field)
    assert_422(ana.patch(f"{URL}/{existing}", json={field: value}), field)
    assert rows() == stored


FOREIGN = [(event_type, field, value) for event_type in TYPES for field, value in ALL_CRITERIA.items()
           if field not in CRITERIA[event_type]]


@pytest.mark.parametrize("null", [False, True], ids=["value", "null"])
@pytest.mark.parametrize("event_type, field, value", FOREIGN, ids=[f"{t}-{f}" for t, f, _ in FOREIGN])
def test_criteria_of_another_type_are_rejected_even_when_null(ana, add, rows, event_type, field, value, null):
    [existing] = add(event_type=event_type)
    stored, sent = rows(), {field: None if null else value}

    assert_422(ana.post(URL, json={"event_type": event_type, **sent}), field)
    assert_422(ana.patch(f"{URL}/{existing}", json=sent), field)
    assert rows() == stored


@pytest.mark.parametrize("event_type", TYPES)
def test_null_means_that_an_own_criterion_is_not_set(ana, event_type):
    response = ana.post(URL, json={"event_type": event_type, **dict.fromkeys(CRITERIA[event_type])})
    assert (response.status_code, without_metadata(response.json())) == (201, expected_object(event_type))


@pytest.mark.parametrize("field, value", [
    ("user_id", BEN), ("user_id", ANA), ("user_id", None), ("is_active", True), ("is_active", False), ("id", 5),
    ("created_at", "2026-01-01T00:00:00"), ("updated_at", None), ("email", "x@example.com"), ("max_distance", 5),
    ("Trigger", "on_appearance"), ("min_velocity_km_h", 1),
])
def test_unknown_or_server_controlled_fields_are_rejected_on_create(ana, rows, field, value):
    assert_422(ana.post(URL, json={"event_type": "NEO", field: value}), field)
    assert rows() == []


@pytest.mark.parametrize("value", ["neo", "SOLAR_ECLIPSE", "LUNAR_ECLIPSE", "ASTEROID", "", " NEO", None, 1, ["NEO"], {}])
def test_unknown_event_type_is_rejected(ana, rows, value):
    assert_422(ana.post(URL, json={"event_type": value}), "event_type")
    assert rows() == []


def test_event_type_is_required(ana, rows):
    assert_422(ana.post(URL, json={}), "event_type")
    assert rows() == []


@pytest.mark.parametrize("body", ["", "{", "[]", "null", '"NEO"', "[NaN]", '["\\ud800"]'])
def test_body_must_be_a_json_object(ana, add, rows, body):
    [existing] = add()
    stored = rows()
    assert_422(post_raw(ana, body))
    assert_422(post_raw(ana, body, "PATCH", f"{URL}/{existing}"))
    assert rows() == stored


# --- numere si text care exista doar in JSON-ul brut

FLOAT_FIELDS = [(event_type, field) for event_type, criteria in CRITERIA.items()
                for field, value in criteria.items() if isinstance(value, float)]


@pytest.mark.parametrize("number", ["NaN", "Infinity", "-Infinity", "1e999", "-1e999"])
@pytest.mark.parametrize("event_type, field", [*FLOAT_FIELDS, ("METEOR_SHOWER", "min_zhr"),
                                               ("ECLIPSE", "remind_days_before")])
def test_numbers_that_are_not_finite_are_rejected(ana, add, rows, event_type, field, number):
    [existing] = add(event_type=event_type)
    stored = rows()
    assert_422(post_raw(ana, f'{{"event_type": "{event_type}", "{field}": {number}}}'), field)
    assert_422(post_raw(ana, f'{{"{field}": {number}}}', "PATCH", f"{URL}/{existing}"), field)
    assert rows() == stored


def test_not_finite_numbers_in_other_fields_are_rejected(ana, rows):
    for field in ("event_type", "trigger", "unknown", "hazardous_only"):
        body = {"event_type": '"NEO"', field: "NaN"}
        assert_422(post_raw(ana, "{" + ", ".join(f'"{k}": {v}' for k, v in body.items()) + "}"), field)
    assert rows() == []


@pytest.mark.parametrize("body", [b'{"event_type": "NEO\xff"}', b"[" * 100_000,
                                  b'{"event_type": "NEO", "max_distance_km": ' + b"9" * 5000 + b"}"],
                         ids=["invalid utf-8", "deep nesting", "too many digits"])
def test_a_body_that_cannot_be_parsed_is_rejected_like_the_others(ana, add, rows, body):
    # FastAPI raspunde implicit cu 400 la aceste erori
    [existing] = add()
    stored = rows()
    assert_422(post_raw(ana, body))
    assert_422(post_raw(ana, body, "PATCH", f"{URL}/{existing}"))
    assert rows() == stored


@pytest.mark.parametrize("event_type, field, value", [
    ("SOLAR_FLARE", "min_flare_class", "M\u0665"), ("SOLAR_FLARE", "min_flare_class", "X\uff11.\uff15"),
    ("ECLIPSE", "visibility_region", "a\x00b"), ("ECLIPSE", "visibility_region", "a\r\nb"),
    ("ECLIPSE", "visibility_region", "\u200b"),
], ids=["arabic digit", "wide digits", "null character", "line break", "invisible"])
def test_text_that_only_looks_valid_is_rejected(ana, add, rows, event_type, field, value):
    [existing] = add(event_type=event_type)
    stored = rows()
    assert_422(ana.post(URL, json={"event_type": event_type, field: value}), field)
    assert_422(ana.patch(f"{URL}/{existing}", json={field: value}), field)
    assert rows() == stored


def test_region_accepts_other_languages(ana):
    region = "România, Côte d'Ivoire, 日本"
    response = ana.post(URL, json={"event_type": "ECLIPSE", "visibility_region": region})
    assert (response.status_code, response.json()["visibility_region"]) == (201, region)


SURROGATE = '"\\ud800"'


@pytest.mark.parametrize("event_type, field, value", [
    ("ECLIPSE", "visibility_region", SURROGATE), ("ECLIPSE", "visibility_region", '"Europe\\udfff"'),
    ("ECLIPSE", "visibility_region", '{"\\ud800": 1}'), ("ECLIPSE", "visibility_region", f"[{SURROGATE}]"),
    ("ECLIPSE", "eclipse_type", SURROGATE), ("ECLIPSE", "eclipse_subtype", SURROGATE),
    ("SOLAR_FLARE", "min_flare_class", SURROGATE), ("NEO", "max_distance_km", SURROGATE),
    ("NEO", "hazardous_only", SURROGATE), ("NEO", "visibility_region", SURROGATE), ("NEO", "unknown", SURROGATE),
    ("METEOR_SHOWER", "remind_days_before", SURROGATE),
])
def test_text_that_is_not_unicode_is_rejected(ana, add, rows, event_type, field, value):
    [existing] = add(event_type=event_type)
    stored = rows()
    assert_422(post_raw(ana, f'{{"event_type": "{event_type}", "{field}": {value}}}'), field)
    assert_422(post_raw(ana, f'{{"{field}": {value}}}', "PATCH", f"{URL}/{existing}"), field)
    assert rows() == stored


@pytest.mark.parametrize("value", ["1", "null", SURROGATE, "NaN"])
def test_a_field_name_that_is_not_unicode_is_rejected(ana, add, rows, value):
    [existing] = add()
    stored = rows()
    assert_422(post_raw(ana, f'{{"event_type": "NEO", {SURROGATE}: {value}}}'))
    assert_422(post_raw(ana, f"{{{SURROGATE}: {value}}}", "PATCH", f"{URL}/{existing}"))
    assert rows() == stored


def test_event_type_and_trigger_that_are_not_unicode_are_rejected(ana, rows):
    assert_422(post_raw(ana, f'{{"event_type": {SURROGATE}}}'), "event_type")
    assert_422(post_raw(ana, f'{{"event_type": "NEO", "trigger": {SURROGATE}}}'), "trigger")
    assert rows() == []


# --- declansatorul si reamintirea

@pytest.mark.parametrize("trigger", ["on_appearance", "reminder"])
@pytest.mark.parametrize("event_type", TYPES)
def test_an_explicit_trigger_must_match_the_type(ana, rows, event_type, trigger):
    response = ana.post(URL, json={"event_type": event_type, "trigger": trigger})
    if trigger == TRIGGERS[event_type]:
        assert (response.status_code, without_metadata(response.json())) == (201, expected_object(event_type))
    else:
        assert_422(response, "trigger")
        assert rows() == []


@pytest.mark.parametrize("trigger", [None, "", "REMINDER", "On_Appearance", "daily", 1, True])
@pytest.mark.parametrize("event_type", ["NEO", "ECLIPSE"])
def test_invalid_trigger(ana, rows, event_type, trigger):
    assert_422(ana.post(URL, json={"event_type": event_type, "trigger": trigger}), "trigger")
    assert rows() == []


@pytest.mark.parametrize("event_type", REMINDERS)
@pytest.mark.parametrize("days", [1, 7, 60])
def test_valid_reminder_days(ana, event_type, days):
    created = ana.post(URL, json={"event_type": event_type, "remind_days_before": days})
    assert (created.status_code, created.json()["remind_days_before"]) == (201, days)
    other = ana.post(URL, json={"event_type": event_type}).json()["id"]
    updated = ana.patch(f"{URL}/{other}", json={"remind_days_before": days})
    assert (updated.status_code, updated.json()["remind_days_before"]) == (200, days)


@pytest.mark.parametrize("event_type", REMINDERS)
@pytest.mark.parametrize("days", [0, 61, -1, 10 ** 30, None, "7", 7.0, 7.5, True, [7]])
def test_invalid_reminder_days(ana, add, rows, event_type, days):
    [existing] = add(event_type=event_type, remind_days_before=10)
    stored = rows()
    assert_422(ana.post(URL, json={"event_type": event_type, "remind_days_before": days}), "remind_days_before")
    assert_422(ana.patch(f"{URL}/{existing}", json={"remind_days_before": days}), "remind_days_before")
    assert rows() == stored


@pytest.mark.parametrize("event_type", APPEARANCE)
@pytest.mark.parametrize("days", [7, 0, None])
def test_reminder_days_are_refused_for_alerts_on_appearance(ana, add, rows, event_type, days):
    [existing] = add(event_type=event_type)
    stored = rows()
    assert_422(ana.post(URL, json={"event_type": event_type, "remind_days_before": days}), "remind_days_before")
    assert_422(ana.patch(f"{URL}/{existing}", json={"remind_days_before": days}), "remind_days_before")
    assert rows() == stored


# --- perechile tip / subtip de eclipsa

SUBTYPES = {"solar": {"total", "annular", "hybrid", "partial"}, "lunar": {"total", "partial", "penumbral"}}
SUBTYPES[None] = SUBTYPES["solar"] | SUBTYPES["lunar"]
PAIRS = [(kind, subtype) for kind in SUBTYPES for subtype in sorted(SUBTYPES[None])]


@pytest.mark.parametrize("kind, subtype", PAIRS)
def test_eclipse_pairs_in_every_order(ana, add, rows, kind, subtype):
    pair = {"eclipse_type": kind, "eclipse_subtype": subtype}
    [empty] = add(event_type="ECLIPSE")
    [with_type] = add(event_type="ECLIPSE", eclipse_type=kind)
    [with_subtype] = add(event_type="ECLIPSE", eclipse_subtype=subtype)
    stored = rows()
    requests = [("POST", URL, {"event_type": "ECLIPSE", **pair}),
                ("PATCH", f"{URL}/{empty}", pair),
                ("PATCH", f"{URL}/{with_type}", {"eclipse_subtype": subtype.upper()}),
                ("PATCH", f"{URL}/{with_subtype}", {"eclipse_type": kind})]

    for method, url, body in requests:
        response = ana.request(method, url, json=body)
        if subtype in SUBTYPES[kind]:
            assert response.status_code == (201 if method == "POST" else 200)
            assert without_metadata(response.json()) == expected_object("ECLIPSE", **pair)
        else:
            assert_422(response, "eclipse_subtype")
    if subtype not in SUBTYPES[kind]:
        assert rows() == stored


# --- numele tipurilor din tabela de evenimente

def test_event_type_names_match_the_stored_events(ana, engine):
    with Session(engine) as db:
        persistence.persist_neo_events(db, [neo_event(1)])
        persistence.persist_solar_flare_events(db, [flare_event(1)])
        persistence.persist_cme_events(db, [cme_event(1)])
        persistence.persist_meteor_shower_events(db, meteor_events(2026, 2026)[:1])
        stored = set(db.scalars(select(AstronomicalEvent.event_type)))

    assert stored == set(TYPES) - {"ECLIPSE"}
    for event_type in stored:
        assert ana.post(URL, json={"event_type": event_type}).status_code == 201


# --- lista

def test_empty_list_uses_the_default_paging(ana):
    response = ana.get(URL)
    assert (response.status_code, response.json()) == (
        200, {"total_subscriptions": 0, "limit": 50, "offset": 0, "subscriptions": []})


@pytest.mark.parametrize("query, expected, total", [
    ("", [6, 5, 4, 2, 1], 5),
    ("event_type=NEO", [4, 2, 1], 3),
    ("is_active=true", [5, 4, 1], 3),
    ("is_active=false", [6, 2], 2),
    ("event_type=NEO&is_active=false", [2], 1),
    ("event_type=NEO&is_active=true&limit=1", [4], 2),
    ("event_type=NEO&is_active=true&limit=1&offset=1", [1], 2),
    ("event_type=METEOR_SHOWER", [], 0),
    ("limit=2&offset=1", [5, 4], 5),
    ("offset=5", [], 5),
    (f"user_id={BEN}", [6, 5, 4, 2, 1], 5),
])
def test_list_filters_order_and_total(ana, add, query, expected, total):
    for user, event_type, active in [(ANA, "NEO", True), (ANA, "NEO", False), (BEN, "NEO", True), (ANA, "NEO", True),
                                     (ANA, "ECLIPSE", True), (ANA, "CME", False)]:
        add(user, event_type, is_active=active)
    response = ana.get(f"{URL}?{query}")

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"total_subscriptions", "limit", "offset", "subscriptions"}
    assert [item["id"] for item in body["subscriptions"]] == expected
    assert body["total_subscriptions"] == total
    assert all(set(item) == OBJECT_KEYS for item in body["subscriptions"])


def test_pages_have_no_overlaps_or_gaps_and_the_order_ignores_the_dates(ana, add):
    # created_at scade cand id-ul creste
    for i in range(7):
        add(created_at=datetime(2026, 1, 20 - i), is_active=False)
    pages = [ana.get(URL, params={"limit": 3, "offset": offset}).json() for offset in (0, 3, 6, 9)]

    assert [[item["id"] for item in page["subscriptions"]] for page in pages] == [[7, 6, 5], [4, 3, 2], [1], []]
    assert [(page["total_subscriptions"], page["limit"], page["offset"]) for page in pages] == [
        (7, 3, 0), (7, 3, 3), (7, 3, 6), (7, 3, 9)]


LIST_PARAMETERS = [
    ("limit=1", 200), ("limit=200", 200), ("limit=0", 422), ("limit=201", 422), ("limit=x", 422),
    ("offset=0", 200), (f"offset={MAX_ID}", 200), ("offset=-1", 422), (f"offset={MAX_ID + 1}", 422),
    (f"offset={'9' * 30}", 422), ("event_type=neo", 422), ("event_type=", 422), ("event_type=SOLAR_ECLIPSE", 422),
    ("is_active=maybe", 422),
]


@pytest.mark.parametrize("query, status", LIST_PARAMETERS)
def test_list_parameter_limits(ana, query, status):
    assert ana.get(f"{URL}?{query}").status_code == status


# --- modificarea

def test_patch_changes_only_the_fields_sent(ana, add, engine):
    [target] = add(event_type="ECLIPSE", **CRITERIA["ECLIPSE"])
    [neighbour] = add(event_type="ECLIPSE", **CRITERIA["ECLIPSE"])
    with engine.begin() as connection:
        connection.execute(text("UPDATE subscriptions SET created_at = '2020-01-01 00:00:00.000000', "
                                "updated_at = '2020-01-01 00:00:00.000000'"))
    url, other = f"{URL}/{target}", ana.get(f"{URL}/{neighbour}").json()
    expected = expected_object("ECLIPSE", **CRITERIA["ECLIPSE"])

    steps = [({"min_magnitude": None}, {"min_magnitude": None}),
             ({"visibility_region": "Asia", "remind_days_before": 30},
              {"visibility_region": "Asia", "remind_days_before": 30}),
             ({"eclipse_type": "lunar", "eclipse_subtype": "PENUMBRAL"},
              {"eclipse_type": "lunar", "eclipse_subtype": "penumbral"}),
             ({"eclipse_type": None, "eclipse_subtype": "annular"},
              {"eclipse_type": None, "eclipse_subtype": "annular"}),
             ({"is_active": False}, {"is_active": False}),
             # un abonament inactiv poate fi modificat fara sa fie reactivat
             ({"min_magnitude": -0.5}, {"min_magnitude": -0.5}),
             ({"is_active": True}, {"is_active": True})]
    for sent, changed in steps:
        response = ana.patch(url, json=sent)
        expected.update(changed)
        assert (response.status_code, without_metadata(response.json())) == (200, expected)
        assert response.json() == ana.get(url).json()

    body = ana.get(url).json()
    assert body["created_at"].startswith("2020-01-01") and not body["updated_at"].startswith("2020-01-01")
    assert ana.get(f"{URL}/{neighbour}").json() == other


@pytest.mark.parametrize("event_type", TYPES)
def test_empty_patch_changes_nothing(ana, add, rows, event_type):
    [target] = add(event_type=event_type, updated_at=datetime(2020, 1, 1), **CRITERIA[event_type])
    stored, before = rows(), ana.get(f"{URL}/{target}").json()
    response = ana.patch(f"{URL}/{target}", json={})
    assert (response.status_code, response.json()) == (200, before)
    assert rows() == stored


@pytest.mark.parametrize("event_type", TYPES)
def test_null_clears_every_criterion(ana, add, event_type):
    [target] = add(event_type=event_type, **CRITERIA[event_type])
    response = ana.patch(f"{URL}/{target}", json=dict.fromkeys(CRITERIA[event_type]))
    assert (response.status_code, without_metadata(response.json())) == (200, expected_object(event_type))


REFUSED_FIELDS = [("event_type", "ECLIPSE"), ("event_type", "NEO"), ("event_type", None),
                  ("trigger", "reminder"), ("trigger", "on_appearance"), ("trigger", None),
                  ("is_active", None), ("is_active", 1), ("is_active", "false"),
                  ("remind_days_before", None), ("user_id", BEN), ("user_id", ANA), ("id", 9),
                  ("created_at", None), ("unknown", 1), ("min_zhr", 5), ("eclipse_subtype", "penumbral")]


@pytest.mark.parametrize("field, value", REFUSED_FIELDS)
def test_a_refused_patch_changes_nothing(ana, add, rows, field, value):
    # partea valida a cererii nu se aplica nici ea
    [target] = add(event_type="ECLIPSE", eclipse_type="solar", eclipse_subtype="annular")
    stored = rows()
    assert_422(ana.patch(f"{URL}/{target}", json={"visibility_region": "Asia", field: value}), field)
    assert rows() == stored


def test_every_wrong_field_is_reported(ana, add):
    [target] = add()
    wrong = {"max_distance_km": 0, "min_diameter_km": "1"}
    assert_422(ana.post(URL, json={"event_type": "NEO", **wrong}), *wrong)
    assert_422(ana.patch(f"{URL}/{target}", json=wrong), *wrong)


# --- stergerea

def test_delete_is_permanent(ana, add, rows):
    target, other = add(count=2)
    response = ana.delete(f"{URL}/{target}")

    assert (response.status_code, response.content) == (204, b"")
    assert [row["id"] for row in rows()] == [other]
    for method, body in (("DELETE", None), ("GET", None), ("PATCH", {"is_active": False})):
        again = ana.request(method, f"{URL}/{target}", json=body)
        assert (again.status_code, again.json()) == NOT_FOUND


# --- autentificarea, rolurile si proprietarul

ROUTES = {"create": ("POST", URL, {"event_type": "NEO"}), "list": ("GET", URL, None), "read": ("GET", f"{URL}/1", None),
          "update": ("PATCH", f"{URL}/1", {"is_active": False}), "delete": ("DELETE", f"{URL}/1", None)}


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer junk"}, {"Authorization": "Basic abc"}],
                         ids=["no token", "junk", "basic"])
@pytest.mark.parametrize("method, url, body", ROUTES.values(), ids=ROUTES)
def test_every_route_requires_a_valid_token(ana, add, rows, method, url, body, headers):
    add()
    stored = rows()
    response = TestClient(app).request(method, url, json=body, headers=headers)
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"].startswith("Bearer")
    assert rows() == stored


def test_a_body_that_is_not_json_is_refused_before_the_token_is_checked(ana, add, rows):
    # limitare FastAPI: corpul este citit inaintea autentificarii; nu se salveaza si nu se afla nimic
    add()
    stored = rows()
    for method, url in (("POST", URL), ("PATCH", f"{URL}/1"), ("PATCH", f"{URL}/999")):
        response = TestClient(app).request(method, url, content="{", headers={"Content-Type": "application/json"})
        assert (response.status_code, len(response.json()["detail"])) == (422, 1)
    assert rows() == stored


@pytest.mark.parametrize("method, url, body", ROUTES.values(), ids=ROUTES)
def test_missing_keys_give_503(ana, add, rows, monkeypatch, method, url, body):
    add()
    stored, jwks = rows(), FakeJwks(jwk("main"))
    jwks.failure = httpx.ConnectError("offline")
    validator = jwks.validator()
    monkeypatch.setitem(app.dependency_overrides, get_token_validator, lambda: validator)
    assert ana.request(method, url, json=body).status_code == 503
    assert rows() == stored


@pytest.mark.parametrize("user, claims", [(ANA, {}), (ANA, {"roles": MISSING}), (ANA, {"roles": []}), (ADMIN, {})],
                         ids=["User", "no roles claim", "empty roles", "Admin"])
def test_every_role_manages_its_own_subscriptions(api, add, rows, user, claims):
    [foreign] = add(BEN)
    client = api(user, **claims)
    created = client.post(URL, json={"event_type": "NEO"})
    assert created.status_code == 201
    url = created.headers["Location"]

    assert [item["id"] for item in client.get(URL).json()["subscriptions"]] == [created.json()["id"]]
    assert client.get(url).json() == created.json()
    assert client.patch(url, json={"is_active": False}).json()["is_active"] is False
    assert [(row["id"], row["user_id"]) for row in rows()] == [(foreign, BEN), (created.json()["id"], user)]
    assert client.delete(url).status_code == 204


@pytest.mark.parametrize("user", [ANA, ADMIN], ids=["User", "Admin"])
@pytest.mark.parametrize("method, body", [
    ("GET", None), ("DELETE", None), ("PATCH", {}), ("PATCH", {"is_active": False}), ("PATCH", {"eclipse_type": "solar"}),
    # gresite doar pentru tipul abonamentului: un 422 ar arata ca id-ul exista
    ("PATCH", {"eclipse_type": "lunar"}), ("PATCH", {"eclipse_subtype": "penumbral"}), ("PATCH", {"min_zhr": 5}),
    ("PATCH", {"max_distance_km": None}),
])
def test_a_foreign_subscription_looks_like_a_missing_one(api, add, rows, user, method, body):
    [foreign] = add(BEN, "ECLIPSE", eclipse_type="solar", eclipse_subtype="annular")
    [foreign_neo] = add(BEN, "NEO", max_distance_km=5.0)
    stored, client = rows(), api(user)
    responses = [client.request(method, f"{URL}/{i}", json=body) for i in (foreign, foreign_neo, 999, MAX_ID)]

    assert [(r.status_code, r.json()) for r in responses] == [NOT_FOUND] * 4
    names = [set(r.headers) for r in responses]
    assert all(name == names[0] for name in names)
    assert rows() == stored


@pytest.mark.parametrize("body", [{"event_type": "NEO"}, {"unknown": 1}, {"is_active": None}, {"min_zhr": "5"},
                                  {"user_id": ANA}, {"remind_days_before": None}])
def test_an_invalid_patch_does_not_reveal_a_foreign_subscription(ana, add, rows, body):
    [foreign] = add(BEN, "ECLIPSE")
    stored = rows()
    seen, missing = (ana.patch(f"{URL}/{i}", json=body) for i in (foreign, 999))
    assert seen.status_code in (404, 422)
    assert (seen.status_code, seen.json()) == (missing.status_code, missing.json())
    assert rows() == stored


def test_user_id_never_changes_the_owner(ana, add, rows):
    [foreign], [own] = add(BEN), add(ANA)
    query = f"?user_id={BEN}"
    assert ana.post(URL + query, json={"event_type": "CME"}).status_code == 201
    assert_422(ana.post(URL, json={"event_type": "CME", "user_id": BEN}), "user_id")
    assert_422(ana.patch(f"{URL}/{own}", json={"user_id": BEN}), "user_id")
    assert ana.patch(f"{URL}/{own}{query}", json={"is_active": False}).status_code == 200
    assert ana.get(f"{URL}/{foreign}{query}").status_code == 404
    assert ana.delete(f"{URL}/{foreign}{query}").status_code == 404
    assert [(row["user_id"], row["event_type"]) for row in rows()] == [(BEN, "NEO"), (ANA, "NEO"), (ANA, "CME")]


@pytest.mark.parametrize("value", [0, -1, MAX_ID + 1, "9" * 30, "abc", "1.5"])
@pytest.mark.parametrize("method, body", [("GET", None), ("PATCH", {}), ("DELETE", None)])
def test_invalid_id(ana, method, body, value):
    assert ana.request(method, f"{URL}/{value}", json=body).status_code == 422


def test_put_is_not_available(ana, add):
    add()
    assert ana.put(f"{URL}/1", json={"event_type": "NEO"}).status_code == 405


def test_responses_never_contain_the_user(ana, add):
    add()
    responses = [ana.post(URL, json={"event_type": "NEO"}), ana.get(URL), ana.get(f"{URL}/1"),
                 ana.patch(f"{URL}/1", json={"is_active": False})]
    for response in responses:
        assert response.is_success
        assert "user_id" not in response.text and "@" not in response.text
        assert "3f2b8c1e" not in response.text


def test_openapi_documents_the_statuses():
    paths = app.openapi()["paths"]
    item, matching = sorted(path for path in paths if path.startswith(f"{URL}/"))
    documented = {(path, method): set(operation["responses"]) for path in (URL, item, matching)
                  for method, operation in paths[path].items()}
    assert documented.keys() == {(URL, "get"), (URL, "post"), (item, "get"), (item, "patch"), (item, "delete"),
                                 (matching, "get")}
    for (path, method), expected in {(URL, "post"): {"201", "401", "409", "422"}, (URL, "get"): {"200", "401", "422"},
                                     (item, "get"): {"200", "401", "404", "422"},
                                     (item, "patch"): {"200", "401", "404", "409", "422"},
                                     (item, "delete"): {"204", "401", "404", "422"},
                                     (matching, "get"): {"200", "401", "404", "422"}}.items():
        assert expected <= documented[path, method], (path, method)


def test_json_responses_are_strict_json(ana):
    # NaN din cerere nu apare in raspunsul 422
    response = post_raw(ana, '{"event_type": "NEO", "max_distance_km": NaN}')

    def refuse(value):
        raise AssertionError(value)
    json.loads(response.text, parse_constant=refuse)
