# endpoint-ul GET /api/solar-flares, resolve_date_range si filter_solar_flare_events

from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker

import app.core.dates as dates
from app.core.dates import (DONKI_DEFAULT_WINDOW_DAYS, DONKI_FIRST_DATE, DONKI_LAST_DATE,
                            resolve_date_range)
from app.database.connection import Base, get_db
from app.main import app
from app.schemas.neo import NeoEvent
from app.schemas.solar_flare import SolarFlareEvent
from app.services.filtering import filter_solar_flare_events
from app.services.persistence import persist_neo_events, persist_solar_flare_events

client = TestClient(app)
TODAY = date(2026, 12, 22)


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    monkeypatch.setattr(dates, "utc_today", lambda: TODAY)


@pytest.fixture
def isolated_db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'test_flares_api.db'}")
    Base.metadata.create_all(bind=engine)
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    def override_get_db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    yield session_factory
    app.dependency_overrides.clear()
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


def flare(flare_id, class_type="M1.0", begin=datetime(2026, 12, 1, 12, 0), end_time="auto", region=4000):
    if end_time == "auto":
        end_time = begin + timedelta(minutes=30)
    return SolarFlareEvent(id=flare_id,
                           name=f"{class_type} solar flare",
                           event_date=begin.date(),
                           source="NASA DONKI",
                           class_type=class_type,
                           class_letter=class_type[0],
                           class_magnitude=float(class_type[1:]),
                           begin_time=begin,
                           peak_time=begin + timedelta(minutes=10),
                           end_time=end_time,
                           active_region=region)


def seed(session_factory, *events):
    with session_factory() as db:
        persist_solar_flare_events(db, list(events))


def ids(response):
    return [event["id"] for event in response.json()["events"]]


# resolve_date_range

def test_donki_constants():
    assert DONKI_FIRST_DATE == date(2010, 1, 1)
    assert DONKI_LAST_DATE == date(2100, 12, 31)
    assert DONKI_DEFAULT_WINDOW_DAYS == 30


def test_resolve_both_none_gives_last_30_days_including_today():
    assert resolve_date_range(None, None, 30) == (TODAY - timedelta(days=29), TODAY)


def test_resolve_only_end_date():
    end = date(2026, 6, 15)

    assert resolve_date_range(None, end, 30) == (end - timedelta(days=29), end)


def test_resolve_only_end_date_is_clamped_to_first_date():
    assert resolve_date_range(None, date(2010, 1, 5), 30) == (date(2010, 1, 1), date(2010, 1, 5))


def test_resolve_only_start_date():
    start = date(2026, 6, 15)

    assert resolve_date_range(start, None, 30) == (start, start + timedelta(days=29))


def test_resolve_only_start_date_is_clamped_to_last_date():
    assert resolve_date_range(date(2100, 12, 20), None, 30) == (date(2100, 12, 20), date(2100, 12, 31))


def test_resolve_both_dates_are_unchanged():
    assert resolve_date_range(date(2026, 1, 1), date(2026, 1, 1), 30) == (date(2026, 1, 1), date(2026, 1, 1))


def test_resolve_long_range_has_no_cap():
    assert resolve_date_range(date(2011, 1, 1), date(2024, 12, 31), 30) == (date(2011, 1, 1), date(2024, 12, 31))


def test_resolve_end_before_start_raises():
    with pytest.raises(ValueError):
        resolve_date_range(date(2026, 5, 2), date(2026, 5, 1), 30)


# filter_solar_flare_events

def sample_flares():
    return [flare("a", "C5.0"), flare("b", "M9.9"), flare("c", "M10.0"), flare("d", "X1.0"), flare("e", "X9.3")]


def class_ids(events):
    return [event.id for event in events]


def test_filter_none_keeps_all():
    assert class_ids(filter_solar_flare_events(sample_flares(), None)) == ["a", "b", "c", "d", "e"]


def test_filter_threshold_is_inclusive():
    assert class_ids(filter_solar_flare_events(sample_flares(), "C5.0")) == ["a", "b", "c", "d", "e"]
    assert class_ids(filter_solar_flare_events(sample_flares(), "X9.3")) == ["e"]


def test_filter_compares_flux_not_letters():
    # M10.0 are acelasi flux ca X1.0
    assert class_ids(filter_solar_flare_events(sample_flares(), "X")) == ["c", "d", "e"]
    assert class_ids(filter_solar_flare_events(sample_flares(), "M10")) == ["c", "d", "e"]
    assert class_ids(filter_solar_flare_events(sample_flares(), "X1")) == ["c", "d", "e"]
    assert class_ids(filter_solar_flare_events(sample_flares(), "M")) == ["b", "c", "d", "e"]


def test_filter_accepts_lowercase():
    flares = [flare("a", "M2.0"), flare("b", "M2.3"), flare("c", "M2.4")]

    assert class_ids(filter_solar_flare_events(flares, "m2.3")) == ["b", "c"]


@pytest.mark.parametrize("value", ["Q1", "M0", "M-1", "", "M2.3.4", "MX", "1.5"])
def test_filter_invalid_class_raises(value):
    with pytest.raises(ValueError):
        filter_solar_flare_events(sample_flares(), value)


# API: interval

def test_default_window_is_last_30_days_including_today(isolated_db):
    seed(isolated_db,
         flare("old", begin=datetime(2026, 11, 22, 23, 59)),
         flare("first", begin=datetime(2026, 11, 23, 0, 0)),
         flare("last", begin=datetime(2026, 12, 22, 23, 59)),
         flare("future", begin=datetime(2026, 12, 23, 0, 0)))

    response = client.get("/api/solar-flares")

    body = response.json()
    assert response.status_code == 200
    assert (body["start_date"], body["end_date"]) == ("2026-11-23", "2026-12-22")
    assert ids(response) == ["first", "last"]
    assert (body["total_events"], body["matched_events"]) == (2, 2)


def test_only_end_date_uses_the_30_days_before_it(isolated_db):
    seed(isolated_db,
         flare("out", begin=datetime(2026, 5, 15, 10, 0)),
         flare("in", begin=datetime(2026, 5, 16, 10, 0)))

    response = client.get("/api/solar-flares?end_date=2026-06-14")

    body = response.json()
    assert (body["start_date"], body["end_date"]) == ("2026-05-16", "2026-06-14")
    assert ids(response) == ["in"]


def test_only_start_date_uses_the_30_days_from_it(isolated_db):
    seed(isolated_db,
         flare("in", begin=datetime(2026, 6, 14, 10, 0)),
         flare("out", begin=datetime(2026, 6, 15, 10, 0)))

    response = client.get("/api/solar-flares?start_date=2026-05-16")

    body = response.json()
    assert (body["start_date"], body["end_date"]) == ("2026-05-16", "2026-06-14")
    assert ids(response) == ["in"]


def test_explicit_range_bounds_are_inclusive(isolated_db):
    seed(isolated_db,
         flare("before", begin=datetime(2026, 3, 9, 23, 59)),
         flare("start", begin=datetime(2026, 3, 10, 0, 0)),
         flare("late", begin=datetime(2026, 3, 12, 23, 59)),
         flare("after", begin=datetime(2026, 3, 13, 0, 0)))

    response = client.get("/api/solar-flares?start_date=2026-03-10&end_date=2026-03-12")

    body = response.json()
    assert ids(response) == ["start", "late"]
    assert (body["start_date"], body["end_date"]) == ("2026-03-10", "2026-03-12")
    assert body["total_events"] == 2


def test_range_longer_than_60_days_is_accepted(isolated_db):
    seed(isolated_db,
         flare("y2011", begin=datetime(2011, 6, 7, 6, 41)),
         flare("y2017", begin=datetime(2017, 9, 6, 11, 53)),
         flare("y2024", begin=datetime(2024, 5, 14, 16, 51)),
         flare("y2025", begin=datetime(2025, 1, 1, 0, 0)))

    response = client.get("/api/solar-flares?start_date=2011-01-01&end_date=2024-12-31")

    assert response.status_code == 200
    assert ids(response) == ["y2011", "y2017", "y2024"]


def test_end_before_start_returns_422(isolated_db):
    response = client.get("/api/solar-flares?start_date=2026-03-12&end_date=2026-03-11")

    assert response.status_code == 422
    assert response.json() == {"detail": "end_date must not be before start_date"}


@pytest.mark.parametrize("query", ["start_date=2009-12-31", "end_date=2101-01-01",
                                   "start_date=2009-12-31&end_date=2010-01-05",
                                   "start_date=abc"])
def test_dates_outside_limits_return_422(isolated_db, query):
    assert client.get(f"/api/solar-flares?{query}").status_code == 422


def test_boundary_dates_are_accepted(isolated_db):
    seed(isolated_db,
         flare("first", begin=datetime(2010, 1, 1, 0, 0)),
         flare("last", begin=datetime(2100, 12, 31, 23, 59)))

    first = client.get("/api/solar-flares?start_date=2010-01-01")
    last = client.get("/api/solar-flares?end_date=2100-12-31")
    full = client.get("/api/solar-flares?start_date=2010-01-01&end_date=2100-12-31")

    assert first.status_code == last.status_code == full.status_code == 200
    assert ids(first) == ["first"]
    assert (first.json()["start_date"], first.json()["end_date"]) == ("2010-01-01", "2010-01-30")
    assert ids(last) == ["last"]
    assert (last.json()["start_date"], last.json()["end_date"]) == ("2100-12-02", "2100-12-31")
    assert ids(full) == ["first", "last"]


def test_start_date_near_the_last_date_is_clamped(isolated_db):
    body = client.get("/api/solar-flares?start_date=2100-12-25").json()

    assert (body["start_date"], body["end_date"]) == ("2100-12-25", "2100-12-31")


# API: min_class

@pytest.fixture
def classes_db(isolated_db):
    day = datetime(2026, 12, 10, 8, 0)
    seed(isolated_db,
         flare("c10", "C1.0", day + timedelta(hours=1)),
         flare("c99", "C9.9", day + timedelta(hours=2)),
         flare("m1", "M1.0", day + timedelta(hours=3)),
         flare("m49", "M4.9", day + timedelta(hours=4)),
         flare("m5", "M5.0", day + timedelta(hours=5)),
         flare("m99", "M9.9", day + timedelta(hours=6)),
         flare("m100", "M10.0", day + timedelta(hours=7)),
         flare("x1", "X1.0", day + timedelta(hours=8)),
         flare("x93", "X9.3", day + timedelta(hours=9)))
    return isolated_db


def test_min_class_letter_only(classes_db):
    assert ids(client.get("/api/solar-flares?min_class=X")) == ["m100", "x1", "x93"]
    assert ids(client.get("/api/solar-flares?min_class=M")) == ["m1", "m49", "m5", "m99", "m100", "x1", "x93"]


def test_min_class_with_magnitude_and_lowercase(classes_db):
    assert ids(client.get("/api/solar-flares?min_class=m5")) == ["m5", "m99", "m100", "x1", "x93"]
    assert ids(client.get("/api/solar-flares?min_class=M5.0")) == ["m5", "m99", "m100", "x1", "x93"]


def test_min_class_m10_equals_x1(classes_db):
    assert ids(client.get("/api/solar-flares?min_class=M10")) == ids(client.get("/api/solar-flares?min_class=X1"))
    assert ids(client.get("/api/solar-flares?min_class=M10")) == ["m100", "x1", "x93"]


def test_min_class_c1_keeps_everything(classes_db):
    assert len(ids(client.get("/api/solar-flares?min_class=C1.0"))) == 9


def test_total_events_is_counted_before_class_filter(classes_db):
    body = client.get("/api/solar-flares?min_class=X").json()

    assert (body["total_events"], body["matched_events"]) == (9, 3)
    assert body["matched_events"] == len(body["events"])


def test_min_class_above_all_returns_empty(classes_db):
    body = client.get("/api/solar-flares?min_class=X9.4").json()

    assert (body["total_events"], body["matched_events"], body["events"]) == (9, 0, [])


@pytest.mark.parametrize("value", ["Q1", "M0", "M-1", "", "M2.3.4", "MX", "1.5"])
def test_invalid_min_class_returns_422(isolated_db, value):
    response = client.get("/api/solar-flares", params={"min_class": value})

    assert response.status_code == 422
    assert response.json() == {"detail": "min_class must be a flare class such as M, M1.5 or X2"}


def test_min_class_is_validated_even_without_data(isolated_db):
    assert client.get("/api/solar-flares?min_class=Q1&start_date=2026-01-01").status_code == 422


# API: ordonare, campuri, izolare, erori

def test_order_by_begin_time_then_id(isolated_db):
    same = datetime(2026, 12, 5, 10, 0)
    seed(isolated_db,
         flare("FLR-Z", begin=datetime(2026, 12, 6, 1, 0)),
         flare("FLR-B", begin=same),
         flare("FLR-A", begin=same),
         flare("FLR-0", begin=datetime(2026, 12, 4, 23, 0)))

    assert ids(client.get("/api/solar-flares")) == ["FLR-0", "FLR-A", "FLR-B", "FLR-Z"]


def test_response_fields(isolated_db):
    begin = datetime(2026, 12, 5, 10, 15)
    seed(isolated_db, flare("2026-12-05T10:15:00-FLR-001", "X1.5", begin))

    event = client.get("/api/solar-flares").json()["events"][0]

    assert event == {"id": "2026-12-05T10:15:00-FLR-001",
                     "name": "X1.5 solar flare",
                     "event_date": "2026-12-05",
                     "source": "NASA DONKI",
                     "class_type": "X1.5",
                     "class_letter": "X",
                     "class_magnitude": 1.5,
                     "begin_time": "2026-12-05T10:15:00",
                     "peak_time": "2026-12-05T10:25:00",
                     "end_time": "2026-12-05T10:45:00",
                     "active_region": 4000}


def test_null_end_time_and_active_region_are_preserved(isolated_db):
    seed(isolated_db, flare("open", end_time=None, region=None))

    event = client.get("/api/solar-flares").json()["events"][0]

    assert event["end_time"] is None
    assert event["active_region"] is None


def test_empty_database_returns_empty_list(isolated_db):
    response = client.get("/api/solar-flares")

    assert response.status_code == 200
    body = response.json()
    assert (body["total_events"], body["matched_events"], body["events"]) == (0, 0, [])
    assert (body["start_date"], body["end_date"]) == ("2026-11-23", "2026-12-22")


def test_only_flares_are_returned(isolated_db):
    seed(isolated_db, flare("flare", begin=datetime(2026, 12, 10, 12, 0)))
    with isolated_db() as db:
        persist_neo_events(db, [NeoEvent(id="neo:1", name="Rock", event_date=date(2026, 12, 10),
                                         source="NASA JPL CAD", external_id="1:2026-12-10",
                                         close_approach_date=date(2026, 12, 10),
                                         is_potentially_hazardous=False, estimated_diameter_km=1.0,
                                         miss_distance_km=1000.0, relative_velocity_km_h=1000.0,
                                         orbiting_body="Earth")])

    body = client.get("/api/solar-flares").json()

    assert ids(client.get("/api/solar-flares")) == ["flare"]
    assert body["total_events"] == 1


def test_database_error_returns_500_without_internal_details(isolated_db):
    # eroare reala de baza de date: tabelele nu mai exista
    Base.metadata.drop_all(bind=isolated_db.kw["bind"])

    response = client.get("/api/solar-flares")

    assert response.status_code == 500
    assert response.json() == {"detail": "Could not retrieve solar flares"}
    assert "no such table" not in response.text


def test_sqlalchemy_error_from_the_getter_returns_500(isolated_db, monkeypatch):
    import app.routers.solar_flares as router

    def broken(*args, **kwargs):
        raise SQLAlchemyError("boom")

    monkeypatch.setattr(router, "get_solar_flare_events_from_db", broken)

    response = client.get("/api/solar-flares")

    assert response.status_code == 500
    assert response.json() == {"detail": "Could not retrieve solar flares"}
