# GET /api/subscriptions/{id}/matching-events: evenimentele viitoare care se potrivesc deja, fara niciun efect
from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event as sqlalchemy_event
from sqlalchemy import select, text
from sqlalchemy.orm import sessionmaker

import app.main
import app.routers.subscriptions as router_module
from app.core.dates import utc_today
from app.database.connection import Base
from app.mail.sender import LocalFileSender
from app.services import persistence
from app.services.matching import find_matching_subscriptions
from matching_helpers import DAY, EVENTS, cme, eclipse, flare, neo, shower
from subscription_helpers import (ADMIN, ANA, BEN, MAX_ID, TYPES, add, ana, api, engine, sqlite_timeout)  # noqa: F401

PERSIST = {"NEO": persistence.persist_neo_events, "ECLIPSE": persistence.persist_eclipse_events,
           "METEOR_SHOWER": persistence.persist_meteor_shower_events,
           "SOLAR_FLARE": persistence.persist_solar_flare_events, "CME": persistence.persist_cme_events}
YESTERDAY, TOMORROW = DAY - timedelta(days=1), DAY + timedelta(days=1)


def url(subscription_id) -> str:
    return f"/api/subscriptions/{subscription_id}/matching-events"


def on(kind: str, day: date, number: int = 1, **values):
    # un eveniment de tipul abonamentului, cu data canonica data
    moment = datetime.combine(day, datetime.min.time()) + timedelta(hours=number)
    if kind == "NEO":
        # desemnari diferite, altfel importul le ia drept aceeasi apropiere, recalculata
        return neo(number, **{"external_id": f"{day} {number}:{number}", "event_date": day, "close_approach_date": day, **values})
    if kind == "ECLIPSE":
        return eclipse(**{"id": f"E-{day}-{number}", "event_date": day, **values})
    if kind == "METEOR_SHOWER":
        return shower(**{"id": f"M-{day}-{number}", "event_date": day, "peak_at": moment, **values})
    base = flare(**values) if kind == "SOLAR_FLARE" else cme(**values)
    start = {"begin_time": moment, "peak_time": moment} if kind == "SOLAR_FLARE" else {"start_time": moment}
    return base.model_copy(update={"id": f"{kind}-{day}-{number}", "event_date": day, **start})


@pytest.fixture(autouse=True)
def today(monkeypatch):
    monkeypatch.setattr(router_module, "utc_today", lambda: DAY)


@pytest.fixture
def save(engine):  # noqa: F811
    def _save(kind, *events) -> list[int]:
        with sessionmaker(bind=engine)() as db:
            return list(PERSIST[kind](db, list(events)).new_event_ids)
    return _save


def found(response) -> list[str]:
    assert response.status_code == 200, response.text
    return [item.get("external_id", item["id"]) for item in response.json()["events"]]


# ---------- ce evenimente apar ----------

def test_the_real_clock_is_used(ana, add, save, monkeypatch):  # noqa: F811
    # fara ziua fixata: ieri si poimaine, ca testul sa nu depinda de miezul noptii
    monkeypatch.setattr(router_module, "utc_today", utc_today)
    [subscription_id], now = add(ANA, "NEO"), utc_today()
    save("NEO", on("NEO", now - timedelta(days=1)), on("NEO", now + timedelta(days=2), 2))
    assert found(ana.get(url(subscription_id))) == [f"{now + timedelta(days=2)} 2:2"]


@pytest.mark.parametrize("kind", TYPES)
def test_yesterday_is_excluded_today_and_later_are_included(ana, add, save, kind):  # noqa: F811
    [subscription_id] = add(ANA, kind)
    past, today_, tomorrow, far = (on(kind, day) for day in (YESTERDAY, DAY, TOMORROW, date(2050, 1, 1)))
    save(kind, far, past, tomorrow, today_)

    body = ana.get(url(subscription_id)).json()

    assert body["event_type"] == kind
    assert [item["event_date"] for item in body["events"]] == ["2026-12-05", "2026-12-06", "2050-01-01"]
    assert (body["total_events"], body["limit"], body["offset"]) == (3, 50, 0)


PUBLIC = {"NEO": ("/api/neo", {"start_date": DAY, "end_date": DAY}),
          "SOLAR_ECLIPSE": ("/api/eclipses/solar", {"year": 2026}),
          "LUNAR_ECLIPSE": ("/api/eclipses/lunar", {"year": 2026}),
          "METEOR_SHOWER": ("/api/meteor-showers", {"year": 2026}),
          "SOLAR_FLARE": ("/api/solar-flares", {"start_date": DAY, "end_date": DAY}),
          "CME": ("/api/cmes", {"start_date": DAY, "end_date": DAY})}


@pytest.mark.parametrize("event_type", EVENTS)
def test_an_event_looks_exactly_like_in_the_public_list(ana, add, save, monkeypatch, event_type):  # noqa: F811
    event, kind = EVENTS[event_type]
    monkeypatch.setattr(router_module, "utc_today", lambda: date(2026, 1, 1))
    [subscription_id] = add(ANA, kind)
    save(kind, event)
    path, params = PUBLIC[event_type]

    listed = ana.get(path, params=params).json()["events"]

    assert len(listed) == 1 and None not in listed[0].values()
    assert ana.get(url(subscription_id)).json()["events"] == listed


def test_other_event_types_are_not_listed(ana, add, save):  # noqa: F811
    for kind in TYPES:
        save(kind, on(kind, TOMORROW))
    for kind in TYPES:
        [subscription_id] = add(ANA, kind)
        assert len(found(ana.get(url(subscription_id)))) == 1


# criteriile si evenimentele care trec, dintre cele salvate in testul urmator
CASES = [
    ("NEO", {}, {1, 2, 3}), ("NEO", {"hazardous_only": True}, {2}), ("NEO", {"max_distance_km": 1_000_000.0}, {1, 2}),
    ("NEO", {"min_diameter_km": 0.6, "max_distance_km": 1_000_000.0}, {2}),
    ("ECLIPSE", {}, {1, 2, 3}), ("ECLIPSE", {"eclipse_type": "lunar"}, {2}), ("ECLIPSE", {"eclipse_subtype": "partial"}, {3}),
    ("ECLIPSE", {"visibility_region": "EUROPE"}, {1, 2}), ("ECLIPSE", {"min_magnitude": 1.0}, {1, 2}),
    ("METEOR_SHOWER", {}, {1, 2, 3}), ("METEOR_SHOWER", {"min_zhr": 50}, {1, 3}), ("METEOR_SHOWER", {"min_zhr": 500}, set()),
    ("SOLAR_FLARE", {}, {1, 2, 3}), ("SOLAR_FLARE", {"min_flare_class": "M5"}, {2, 3}), ("SOLAR_FLARE", {"min_flare_class": "X1"}, {3}),
    ("CME", {}, {1, 2, 3}), ("CME", {"min_cme_speed_km_s": 800.0}, {1, 3}),
]


@pytest.mark.parametrize("kind, criteria, expected", CASES)
@pytest.mark.parametrize("is_active", [True, False])
def test_the_result_is_the_same_as_for_the_emails(ana, engine, add, save, kind, criteria, expected,  # noqa: F811
                                                  is_active):
    different = {"NEO": [{}, {"is_potentially_hazardous": True, "estimated_diameter_km": 0.6}, {"miss_distance_km": 1_000_001.0}],
                 "ECLIPSE": [{}, {"eclipse_type": "lunar"},
                             {"eclipse_subtype": "partial", "visibility_regions": "Africa", "magnitude": 0.5}],
                 "METEOR_SHOWER": [{}, {"zhr": 49}, {"zhr": 50}],
                 "SOLAR_FLARE": [{}, {"class_type": "M5.0"}, {"class_type": "X1.0"}],
                 "CME": [{}, {"speed_km_s": None}, {"speed_km_s": 900.0}]}[kind]
    event_ids = save(kind, *[on(kind, TOMORROW, number, **values) for number, values in enumerate(different, 1)])
    [subscription_id] = add(ANA, kind, is_active=is_active, **criteria)

    names = found(ana.get(url(subscription_id)))

    assert sorted(int(name[-1]) for name in names) == sorted(expected)
    # emailurile: find_matching_subscriptions, care cere si un abonament activ
    with sessionmaker(bind=engine)() as db:
        db.execute(text("UPDATE subscriptions SET is_active = 1"))
        emailed = {number for number, event_id in enumerate(event_ids, 1)
                   if [item.id for item in find_matching_subscriptions(db, event_id)] == [subscription_id]}
    assert emailed == expected


# ---------- ordinea si paginarea ----------

def test_by_date_then_by_id_and_pages_cover_everything_once(ana, engine, add, save):  # noqa: F811
    [subscription_id] = add(ANA, "NEO", max_distance_km=1_000_000.0)
    # salvate in alta ordine decat a datei; al treilea nu se potriveste
    save("NEO", on("NEO", TOMORROW, 3), on("NEO", TOMORROW, 1), on("NEO", TOMORROW, 2, miss_distance_km=2_000_000.0),
         on("NEO", DAY, 5), on("NEO", TOMORROW, 4), on("NEO", DAY, 4))
    with engine.connect() as connection:
        expected = [row.external_id for row in connection.execute(text(
            "SELECT external_id, start_date, id FROM astronomical_events")).all()]
    expected = [expected[index] for index in (3, 5, 0, 1, 4)]

    assert found(ana.get(url(subscription_id))) == expected
    pages = [ana.get(url(subscription_id), params={"limit": 2, "offset": offset}) for offset in (0, 2, 4, 6)]
    assert [found(page) for page in pages] == [expected[:2], expected[2:4], expected[4:], []]
    assert [page.json()["total_events"] for page in pages] == [5] * 4


def test_the_default_page_has_50_and_the_largest_200(ana, add, save):  # noqa: F811
    [subscription_id] = add(ANA, "NEO")
    save("NEO", *[on("NEO", TOMORROW, number) for number in range(1, 202)])

    assert len(found(ana.get(url(subscription_id)))) == 50
    assert len(found(ana.get(url(subscription_id), params={"limit": 200}))) == 200
    assert ana.get(url(subscription_id)).json()["total_events"] == 201


@pytest.mark.parametrize("kind", TYPES)
def test_nothing_matches(ana, add, kind):  # noqa: F811
    [subscription_id] = add(ANA, kind)
    assert ana.get(url(subscription_id)).json() == {"event_type": kind, "total_events": 0, "limit": 50, "offset": 0,
                                                    "events": []}


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 201}, {"limit": "x"}, {"offset": -1},
                                    {"offset": MAX_ID + 1}])
def test_invalid_paging_is_refused(ana, add, params):  # noqa: F811
    assert ana.get(url(add()[0]), params=params).status_code == 422


def test_both_eclipse_types_are_ordered_together(ana, add, save):  # noqa: F811
    [subscription_id] = add(ANA, "ECLIPSE")
    save("ECLIPSE", on("ECLIPSE", TOMORROW, 1), on("ECLIPSE", DAY, 2, eclipse_type="lunar"),
         on("ECLIPSE", TOMORROW, 3, eclipse_type="lunar"), on("ECLIPSE", DAY, 4))
    assert [name[-1] for name in found(ana.get(url(subscription_id)))] == ["2", "4", "1", "3"]


@pytest.mark.parametrize("kind", TYPES)
def test_the_events_are_read_with_one_query(ana, engine, add, save, kind):  # noqa: F811
    [subscription_id] = add(ANA, kind)
    save(kind, on(kind, TOMORROW))
    ana.get(url(subscription_id))  # prima cerere creeaza utilizatorul, daca lipseste
    statements = []
    sqlalchemy_event.listen(engine, "before_cursor_execute", lambda *args: statements.append(args[2]))

    def read(expected: int) -> int:
        statements.clear()
        assert len(found(ana.get(url(subscription_id)))) == expected
        return len(statements)

    with_one = read(1)
    save(kind, *[on(kind, TOMORROW, number) for number in range(2, 12)])
    # niciun SELECT in plus pentru fiecare eveniment, din nicio tabela
    assert read(11) == with_one
    [query] = [statement for statement in statements if "astronomical_events" in statement]
    # verificata si in SQL: SQLite poate da intamplator aceeasi ordine fara id
    assert query.endswith("ORDER BY astronomical_events.start_date, astronomical_events.id")


def test_only_the_requested_event_types_are_read(engine, save):  # noqa: F811
    # ambele tipuri de eclipsa au aceeasi tabela de detalii
    save("ECLIPSE", on("ECLIPSE", TOMORROW), on("ECLIPSE", TOMORROW, 2, eclipse_type="lunar"))
    with sessionmaker(bind=engine)() as db:
        assert [[event.eclipse_type for event in persistence.get_upcoming_events_from_db(db, types, DAY)] for types in
                (("SOLAR_ECLIPSE",), ("LUNAR_ECLIPSE",), ("SOLAR_ECLIPSE", "LUNAR_ECLIPSE"))] == [
            ["solar"], ["lunar"], ["solar", "lunar"]]


# ---------- ownership ----------

def test_a_foreign_and_a_missing_subscription_give_the_same_404(api, add, save):  # noqa: F811
    [bens] = add(BEN, "NEO")
    save("NEO", on("NEO", TOMORROW))
    assert len(found(api(BEN).get(url(bens)))) == 1

    for user in (ANA, ADMIN):
        foreign, missing = api(user).get(url(bens)), api(user).get(url(999))
        assert foreign.status_code == missing.status_code == 404
        assert foreign.json() == missing.json() == {"detail": "Subscription not found"}


@pytest.mark.parametrize("subscription_id", [0, -1, MAX_ID + 1, "x"])
def test_an_impossible_id_is_refused(ana, subscription_id):  # noqa: F811
    assert ana.get(url(subscription_id)).status_code == 422


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer junk"}])
def test_a_token_is_required(api, add, headers):  # noqa: F811
    api()
    client = TestClient(app.main.app)
    # acelasi raspuns, indiferent daca abonamentul exista
    responses = [client.get(url(number), headers=headers) for number in (add()[0], 999)]
    assert [response.status_code for response in responses] == [401, 401]
    assert responses[0].json() == responses[1].json()


# ---------- fara efecte si erori ----------

@pytest.mark.parametrize("kind", TYPES)
def test_the_preview_only_reads(ana, engine, add, save, monkeypatch, kind):  # noqa: F811
    def forbidden(*args, **kwargs):
        raise AssertionError("the preview must not send emails")

    monkeypatch.setattr(LocalFileSender, "send", forbidden)
    [subscription_id] = add(ANA, kind)
    save(kind, on(kind, DAY), on(kind, TOMORROW, 2))

    def snapshot() -> dict:
        with engine.connect() as connection:
            return {name: connection.execute(select(table)).all() for name, table in Base.metadata.tables.items()}

    before = snapshot()
    assert before["notifications"] == []
    # NEO, exploziile si CME au deja mesaje in outbox, de la import
    assert len(before["outbox"]) == (2 if kind in ("NEO", "SOLAR_FLARE", "CME") else 0)

    first, second = ana.get(url(subscription_id)), ana.get(url(subscription_id))

    assert len(found(first)) == 2 and first.json() == second.json()
    assert snapshot() == before


@pytest.mark.parametrize("table", ["subscriptions", "asteroids"])
def test_a_database_error_gives_500_without_details(ana, engine, add, caplog, table):  # noqa: F811
    [subscription_id] = add(ANA, "NEO")
    with engine.begin() as connection:
        connection.execute(text(f"ALTER TABLE {table} RENAME TO broken"))

    response = ana.get(url(subscription_id))

    assert (response.status_code, response.json()) == (500, {"detail": "Could not retrieve the matching events"})
    assert "no such table" in caplog.text
    assert "[SQL parameters hidden" in caplog.text and "[parameters:" not in caplog.text
