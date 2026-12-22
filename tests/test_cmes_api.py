# endpoint-ul GET /api/cmes si filter_cme_events

from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker

import app.core.dates as dates
from app.database.connection import Base, get_db
from app.main import app
from app.schemas.cme import CmeEvent
from app.schemas.solar_flare import SolarFlareEvent
from app.services.filtering import filter_cme_events
from app.services.persistence import persist_cme_events, persist_solar_flare_events

client = TestClient(app)
TODAY = date(2026, 12, 22)
DETAIL_FIELDS = ["start_time", "speed_km_s", "half_angle_deg", "cme_type", "analysis_feature_code",
                 "analysis_submission_time", "earth_impact", "earth_arrival_time",
                 "earth_impact_model_completion_time", "earth_impact_simulation_id",
                 "earth_impact_simulation_au", "earth_impact_feature_code"]


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    monkeypatch.setattr(dates, "utc_today", lambda: TODAY)


@pytest.fixture(autouse=True)
def donki_is_blocked(monkeypatch):
    import app.services.nasa_donki as nasa_donki

    def forbidden(*args, **kwargs):
        raise AssertionError("the API must not contact DONKI")

    monkeypatch.setattr(nasa_donki.httpx, "Client", forbidden)


@pytest.fixture
def isolated_db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'test_cmes_api.db'}")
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


def cme(cme_id, start=datetime(2026, 12, 10, 12, 0), speed=800.0, impact="none_or_little", **extra):
    values = dict(id=cme_id, name=f"CME {cme_id}", event_date=start.date(), source="NASA DONKI",
                  start_time=start, speed_km_s=speed, half_angle_deg=30.0, cme_type="C",
                  analysis_feature_code="LASCO_C3", analysis_submission_time=start + timedelta(hours=2),
                  earth_impact=impact)
    values.update(extra)
    return CmeEvent(**values)


def seed(session_factory, *events):
    with session_factory() as db:
        persist_cme_events(db, list(events))


def ids(response):
    return [event["id"] for event in response.json()["events"]]


def at(day, hour=12, minute=0):
    return datetime(day.year, day.month, day.day, hour, minute)


# filter_cme_events

def sample_cmes():
    return [cme("none", speed=None), cme("slow", speed=300.0), cme("eq", speed=500.0),
            cme("fast", speed=900.0), cme("zero", speed=0.0)]


def names(events):
    return [event.id for event in events]


def test_filter_none_keeps_all_including_null_speeds():
    assert names(filter_cme_events(sample_cmes(), None)) == ["none", "slow", "eq", "fast", "zero"]
    assert names(filter_cme_events(sample_cmes())) == ["none", "slow", "eq", "fast", "zero"]


def test_filter_zero_keeps_every_non_null_speed_and_drops_null():
    assert names(filter_cme_events(sample_cmes(), 0)) == ["slow", "eq", "fast", "zero"]


def test_filter_threshold_is_inclusive():
    assert names(filter_cme_events(sample_cmes(), 500.0)) == ["eq", "fast"]


def test_filter_mixes_below_equal_and_above():
    assert names(filter_cme_events(sample_cmes(), 501.0)) == ["fast"]
    assert names(filter_cme_events(sample_cmes(), 299.0)) == ["slow", "eq", "fast"]
    assert names(filter_cme_events(sample_cmes(), 1000.0)) == []


# intervale

def test_default_window_is_last_30_days_including_today(isolated_db):
    seed(isolated_db,
         cme("old", at(TODAY - timedelta(days=30))),
         cme("first", at(TODAY - timedelta(days=29))),
         cme("today", at(TODAY, 23, 59)))

    body = client.get("/api/cmes").json()

    assert body["start_date"] == (TODAY - timedelta(days=29)).isoformat()
    assert body["end_date"] == TODAY.isoformat()
    assert [event["id"] for event in body["events"]] == ["first", "today"]


def test_explicit_bounds_are_inclusive(isolated_db):
    seed(isolated_db,
         cme("before", datetime(2026, 5, 31, 23, 59)),
         cme("first", datetime(2026, 6, 1, 0, 0)),
         cme("last", datetime(2026, 6, 10, 23, 59)),
         cme("after", datetime(2026, 6, 11, 0, 0)))

    response = client.get("/api/cmes", params={"start_date": "2026-06-01", "end_date": "2026-06-10"})

    assert response.status_code == 200
    assert ids(response) == ["first", "last"]


def test_only_start_date_gives_30_day_window(isolated_db):
    seed(isolated_db,
         cme("in_first", datetime(2026, 6, 1, 1, 0)),
         cme("in_last", datetime(2026, 6, 30, 22, 0)),
         cme("out", datetime(2026, 7, 1, 1, 0)))

    body = client.get("/api/cmes", params={"start_date": "2026-06-01"}).json()

    assert body["start_date"] == "2026-06-01"
    assert body["end_date"] == "2026-06-30"
    assert [event["id"] for event in body["events"]] == ["in_first", "in_last"]


def test_only_end_date_gives_30_days_ending_on_it(isolated_db):
    seed(isolated_db,
         cme("out", datetime(2026, 5, 31, 22, 0)),
         cme("in_first", datetime(2026, 6, 1, 1, 0)),
         cme("in_last", datetime(2026, 6, 30, 22, 0)))

    body = client.get("/api/cmes", params={"end_date": "2026-06-30"}).json()

    assert body["start_date"] == "2026-06-01"
    assert body["end_date"] == "2026-06-30"
    assert [event["id"] for event in body["events"]] == ["in_first", "in_last"]


def test_only_end_date_is_clamped_to_first_date(isolated_db):
    body = client.get("/api/cmes", params={"end_date": "2010-01-10"}).json()

    assert body["start_date"] == "2010-01-01"
    assert body["end_date"] == "2010-01-10"


def test_only_start_date_is_clamped_to_last_date(isolated_db):
    body = client.get("/api/cmes", params={"start_date": "2100-12-20"}).json()

    assert body["start_date"] == "2100-12-20"
    assert body["end_date"] == "2100-12-31"


def test_range_longer_than_60_days_is_accepted(isolated_db):
    seed(isolated_db, cme("early", datetime(2026, 1, 5, 3, 0)), cme("late", datetime(2026, 12, 5, 3, 0)))

    response = client.get("/api/cmes", params={"start_date": "2026-01-01", "end_date": "2026-12-31"})

    assert response.status_code == 200
    assert ids(response) == ["early", "late"]


def test_end_before_start_returns_422(isolated_db):
    response = client.get("/api/cmes", params={"start_date": "2026-05-02", "end_date": "2026-05-01"})

    assert response.status_code == 422
    assert response.json() == {"detail": "end_date must not be before start_date"}


@pytest.mark.parametrize("params", [{"start_date": "2009-12-31"}, {"end_date": "2009-12-31"},
                                    {"start_date": "2101-01-01"}, {"end_date": "2101-01-01"}])
def test_dates_outside_supported_range_return_422(isolated_db, params):
    assert client.get("/api/cmes", params=params).status_code == 422


def test_boundary_dates_are_accepted(isolated_db):
    seed(isolated_db, cme("first", datetime(2010, 1, 1, 0, 30)), cme("last", datetime(2100, 12, 31, 23, 30)))

    assert client.get("/api/cmes", params={"start_date": "2010-01-01", "end_date": "2010-01-31"}).status_code == 200
    response = client.get("/api/cmes", params={"start_date": "2100-12-01", "end_date": "2100-12-31"})
    assert response.status_code == 200
    assert ids(response) == ["last"]
    assert ids(client.get("/api/cmes", params={"start_date": "2010-01-01", "end_date": "2010-01-31"})) == ["first"]


# filtru viteza

def speed_db(isolated_db):
    seed(isolated_db,
         cme("none", at(TODAY - timedelta(days=5), 1), speed=None),
         cme("slow", at(TODAY - timedelta(days=5), 2), speed=300.0),
         cme("eq", at(TODAY - timedelta(days=5), 3), speed=500.0),
         cme("fast", at(TODAY - timedelta(days=5), 4), speed=900.0),
         cme("zero", at(TODAY - timedelta(days=5), 5), speed=0.0))


def test_null_speed_is_kept_without_filter(isolated_db):
    speed_db(isolated_db)

    assert ids(client.get("/api/cmes")) == ["none", "slow", "eq", "fast", "zero"]


def test_min_speed_zero_keeps_non_null_and_excludes_null(isolated_db):
    speed_db(isolated_db)

    response = client.get("/api/cmes", params={"min_speed_km_s": 0})

    assert response.status_code == 200
    assert ids(response) == ["slow", "eq", "fast", "zero"]


def test_min_speed_is_inclusive(isolated_db):
    speed_db(isolated_db)

    assert ids(client.get("/api/cmes", params={"min_speed_km_s": 500})) == ["eq", "fast"]
    assert ids(client.get("/api/cmes", params={"min_speed_km_s": 500.5})) == ["fast"]
    assert ids(client.get("/api/cmes", params={"min_speed_km_s": 299.9})) == ["slow", "eq", "fast"]
    assert ids(client.get("/api/cmes", params={"min_speed_km_s": 1000})) == []


def test_total_events_is_before_filter_and_matched_events_after(isolated_db):
    speed_db(isolated_db)

    body = client.get("/api/cmes", params={"min_speed_km_s": 500}).json()

    assert body["total_events"] == 5
    assert body["matched_events"] == 2
    assert len(body["events"]) == 2


def test_without_filter_total_equals_matched(isolated_db):
    speed_db(isolated_db)

    body = client.get("/api/cmes").json()

    assert body["total_events"] == body["matched_events"] == 5


@pytest.mark.parametrize("value", ["-1", "-0.1", "abc"])
def test_invalid_min_speed_returns_422(isolated_db, value):
    assert client.get("/api/cmes", params={"min_speed_km_s": value}).status_code == 422


# earth impact

def test_earth_impact_predicted_for_all_states(isolated_db):
    states = ["not_modeled", "incomplete", "none_or_little", "glancing_blow", "minor_impact", "impact"]
    day = TODAY - timedelta(days=3)
    seed(isolated_db, *[cme(state, at(day, index), impact=state) for index, state in enumerate(states)])

    events = {event["id"]: event for event in client.get("/api/cmes").json()["events"]}

    assert events["not_modeled"]["earth_impact_predicted"] is None
    assert events["incomplete"]["earth_impact_predicted"] is None
    assert events["none_or_little"]["earth_impact_predicted"] is False
    assert events["glancing_blow"]["earth_impact_predicted"] is True
    assert events["minor_impact"]["earth_impact_predicted"] is True
    assert events["impact"]["earth_impact_predicted"] is True
    for state in states:
        assert events[state]["earth_impact"] == state


# continutul raspunsului

def test_response_has_all_base_and_detail_fields_with_correct_values(isolated_db):
    start = datetime(2026, 12, 10, 8, 36)
    seed(isolated_db, cme("2026-12-10T08:36:00-CME-001", start, speed=1234.5, impact="glancing_blow",
                          half_angle_deg=42.0, cme_type="O", analysis_feature_code="LASCO_C2",
                          analysis_submission_time=datetime(2026, 12, 10, 10, 15),
                          earth_arrival_time=datetime(2026, 12, 13, 4, 30),
                          earth_impact_model_completion_time=datetime(2026, 12, 10, 14, 0),
                          earth_impact_simulation_id=987654, earth_impact_simulation_au=2.0,
                          earth_impact_feature_code="LASCO_C3"))

    response = client.get("/api/cmes")

    assert response.status_code == 200
    event = response.json()["events"][0]
    assert event["id"] == "2026-12-10T08:36:00-CME-001"
    assert event["name"] == "CME 2026-12-10T08:36:00-CME-001"
    assert event["event_date"] == "2026-12-10"
    assert event["source"] == "NASA DONKI"
    assert event["start_time"] == "2026-12-10T08:36:00"
    assert event["speed_km_s"] == 1234.5
    assert event["half_angle_deg"] == 42.0
    assert event["cme_type"] == "O"
    assert event["analysis_feature_code"] == "LASCO_C2"
    assert event["analysis_submission_time"] == "2026-12-10T10:15:00"
    assert event["earth_impact"] == "glancing_blow"
    assert event["earth_arrival_time"] == "2026-12-13T04:30:00"
    assert event["earth_impact_model_completion_time"] == "2026-12-10T14:00:00"
    assert event["earth_impact_simulation_id"] == 987654
    assert event["earth_impact_simulation_au"] == 2.0
    assert event["earth_impact_feature_code"] == "LASCO_C3"
    assert event["earth_impact_predicted"] is True
    for field in DETAIL_FIELDS + ["earth_impact_predicted", "id", "name", "event_date", "source"]:
        assert field in event


def test_null_optional_fields_stay_null(isolated_db):
    seed(isolated_db, cme("bare", speed=None, impact="not_modeled", half_angle_deg=None, cme_type=None,
                          analysis_feature_code=None, analysis_submission_time=None))

    event = client.get("/api/cmes", params={"start_date": "2026-12-01", "end_date": "2026-12-20"}).json()["events"][0]

    for field in ["speed_km_s", "half_angle_deg", "cme_type", "analysis_feature_code",
                  "analysis_submission_time", "earth_arrival_time", "earth_impact_model_completion_time",
                  "earth_impact_simulation_id", "earth_impact_simulation_au", "earth_impact_feature_code",
                  "earth_impact_predicted"]:
        assert field in event
        assert event[field] is None, field
    assert event["earth_impact"] == "not_modeled"


def test_events_are_ordered_by_start_time_then_id(isolated_db):
    same = datetime(2026, 12, 12, 6, 0)
    seed(isolated_db,
         cme("late", datetime(2026, 12, 15, 1, 0)),
         cme("b", same),
         cme("a", same),
         cme("early", datetime(2026, 12, 2, 23, 0)))

    assert ids(client.get("/api/cmes")) == ["early", "a", "b", "late"]


def test_empty_database_returns_200_with_zero_events(isolated_db):
    response = client.get("/api/cmes")

    assert response.status_code == 200
    body = response.json()
    assert body["events"] == []
    assert body["total_events"] == 0
    assert body["matched_events"] == 0


def test_only_cmes_are_returned(isolated_db):
    seed(isolated_db, cme("cme_one", datetime(2026, 12, 10, 12, 0)))
    begin = datetime(2026, 12, 10, 12, 0)
    with isolated_db() as db:
        persist_solar_flare_events(db, [SolarFlareEvent(
            id="flare", name="M1.0 solar flare", event_date=begin.date(), source="NASA DONKI",
            class_type="M1.0", class_letter="M", class_magnitude=1.0, begin_time=begin,
            peak_time=begin + timedelta(minutes=10), end_time=begin + timedelta(minutes=30),
            active_region=4000)])

    body = client.get("/api/cmes").json()

    assert [event["id"] for event in body["events"]] == ["cme_one"]
    assert body["total_events"] == 1


# erori

def test_database_error_returns_500_without_internal_details(isolated_db):
    # eroare reala de baza de date: tabelele nu mai exista
    Base.metadata.drop_all(bind=isolated_db.kw["bind"])

    response = client.get("/api/cmes")

    assert response.status_code == 500
    assert response.json() == {"detail": "Could not retrieve CMEs"}
    assert "no such table" not in response.text
    assert "Traceback" not in response.text


def test_sqlalchemy_error_from_the_getter_returns_500(isolated_db, monkeypatch):
    import app.routers.cmes as router

    def broken(*args, **kwargs):
        raise SQLAlchemyError("boom")

    monkeypatch.setattr(router, "get_cme_events_from_db", broken)

    response = client.get("/api/cmes")

    assert response.status_code == 500
    assert response.json() == {"detail": "Could not retrieve CMEs"}
    assert "boom" not in response.text
