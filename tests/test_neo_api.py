# GET /api/neo citeste doar din baza de date; o populam ca jobul de import

from datetime import date, datetime, timezone
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.main import app
from app.database.connection import Base, get_db
from app.schemas.neo import NeoEvent
from app.services.persistence import persist_neo_events
import app.core.dates as dates


def neo(asteroid_id, day, name="Asteroid Alpha", hazardous=True, diameter=0.7,
        distance=5_000_000, velocity=30_000):
    return NeoEvent(id=asteroid_id,
                    external_id=f"{asteroid_id}:{day.isoformat()}",
                    name=name,
                    event_date=day,
                    source="NASA JPL CAD",
                    close_approach_date=day,
                    is_potentially_hazardous=hazardous,
                    estimated_diameter_km=diameter,
                    miss_distance_km=distance,
                    relative_velocity_km_h=velocity,
                    orbiting_body="Earth")


@pytest.fixture
def api_test_environment(tmp_path):
    # baza de date temporara, izolata de baza reala
    test_engine = create_engine(f"sqlite:///{tmp_path / 'test_api.db'}")
    Base.metadata.create_all(bind=test_engine)
    TestingSessionLocal = sessionmaker(bind=test_engine, autoflush=False, autocommit=False,)

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db

    yield TestClient(app), TestingSessionLocal

    app.dependency_overrides.clear()
    Base.metadata.drop_all(bind=test_engine)
    test_engine.dispose()


def seed(session_factory, *events):
    with session_factory() as db:
        persist_neo_events(db, list(events))


def test_get_neo_returns_stored_events(api_test_environment):
    client, session_factory = api_test_environment
    seed(session_factory, neo("12345", date(2026, 11, 10)))

    response = client.get("/api/neo?start_date=2026-11-10")

    assert response.status_code == 200
    data = response.json()
    assert data["start_date"] == "2026-11-10"
    assert data["end_date"] == "2026-11-17"
    assert data["total_events"] == 1
    assert data["matched_events"] == 1
    assert data["events"][0] == {"id": "12345",
                                 "external_id": "12345:2026-11-10",
                                 "name": "Asteroid Alpha",
                                 "event_date": "2026-11-10",
                                 "source": "NASA JPL CAD",
                                 "close_approach_date": "2026-11-10",
                                 "is_potentially_hazardous": True,
                                 "estimated_diameter_km": 0.7,
                                 "miss_distance_km": 5_000_000,
                                 "relative_velocity_km_h": 30_000,
                                 "orbiting_body": "Earth"}


def test_window_is_inclusive_and_ordered(api_test_environment):
    client, session_factory = api_test_environment
    seed(session_factory,
         neo("1", date(2026, 11, 9), name="Before"),
         neo("2", date(2026, 11, 10), name="First day"),
         neo("3", date(2026, 11, 17), name="Last day"),
         neo("4", date(2026, 11, 18), name="After"),
         neo("5", date(2026, 11, 10), name="Another first day"))

    data = client.get("/api/neo?start_date=2026-11-10&end_date=2026-11-17").json()

    assert [event["name"] for event in data["events"]] == ["Another first day", "First day", "Last day"]
    assert data["total_events"] == 3


def test_default_end_date_is_start_date_plus_seven_days(api_test_environment):
    client, session_factory = api_test_environment
    seed(session_factory,
         neo("1", date(2026, 11, 17), name="Day 8"),
         neo("2", date(2026, 11, 18), name="Day 9"))

    data = client.get("/api/neo?start_date=2026-11-10").json()

    assert data["end_date"] == "2026-11-17"
    assert [event["name"] for event in data["events"]] == ["Day 8"]


def test_end_date_before_start_date_is_rejected(api_test_environment):
    client, _ = api_test_environment

    response = client.get("/api/neo?start_date=2026-11-10&end_date=2026-11-09")

    assert response.status_code == 422


def test_single_day_window_is_allowed(api_test_environment):
    client, session_factory = api_test_environment
    seed(session_factory, neo("1", date(2026, 11, 10)), neo("2", date(2026, 11, 11), name="Next day"))

    data = client.get("/api/neo?start_date=2026-11-10&end_date=2026-11-10").json()

    assert data["total_events"] == 1


def test_matched_events_counts_only_filtered_events(api_test_environment):
    client, session_factory = api_test_environment
    seed(session_factory,
         neo("1", date(2026, 11, 10), distance=500),
         neo("2", date(2026, 11, 10), name="Far", distance=5_000_000))

    data = client.get("/api/neo?start_date=2026-11-10&max_distance_km=1000").json()

    assert data["total_events"] == 2
    assert data["matched_events"] == 1
    assert [event["name"] for event in data["events"]] == ["Asteroid Alpha"]


def test_filters_by_hazard_diameter_and_velocity(api_test_environment):
    client, session_factory = api_test_environment
    seed(session_factory,
         neo("1", date(2026, 11, 10), name="Big fast hazardous", hazardous=True, diameter=2.0, velocity=60_000),
         neo("2", date(2026, 11, 10), name="Small slow", hazardous=False, diameter=0.1, velocity=10_000))

    def names(query):
        data = client.get(f"/api/neo?start_date=2026-11-10&{query}").json()
        return [event["name"] for event in data["events"]]

    assert names("hazardous_only=true") == ["Big fast hazardous"]
    assert names("min_diameter_km=1") == ["Big fast hazardous"]
    assert names("min_velocity_km_h=50000") == ["Big fast hazardous"]


def test_empty_window_returns_an_empty_list(api_test_environment):
    client, _ = api_test_environment

    data = client.get("/api/neo?start_date=2026-11-10").json()

    assert data["total_events"] == 0
    assert data["events"] == []


def test_default_start_date_is_the_current_utc_date(api_test_environment, monkeypatch):
    client, _ = api_test_environment

    # 30 iunie 2030, 23:30 UTC = 1 iulie, 02:30 ora Romaniei;
    # ziua implicita trebuie sa fie 30 iunie (UTC); data e departe de ziua
    # rularii, ca testul sa nu treaca din coincidenta
    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2030, 6, 30, 23, 30, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr(dates, "datetime", FixedClock)

    data = client.get("/api/neo").json()

    assert data["start_date"] == "2030-06-30"
    assert data["end_date"] == "2030-07-07"


def test_database_error_returns_500_without_internal_details(api_test_environment, caplog):
    client, session_factory = api_test_environment
    # eroare reala de baza de date: tabelele nu mai exista
    Base.metadata.drop_all(bind=session_factory.kw["bind"])

    response = client.get("/api/neo?start_date=2026-11-10")

    assert response.status_code == 500
    assert response.json() == {"detail": "Could not retrieve astronomical events"}
    # detaliile tehnice ajung doar in log, nu si la client
    assert "no such table" not in response.text
    assert "Database error while retrieving NEO events" in caplog.text


@pytest.mark.parametrize("param, value", [("start_date", "1899-12-31"), ("start_date", "2201-01-01"),
                                          ("end_date", "1899-12-31"), ("end_date", "2201-01-01")])
def test_dates_outside_the_supported_range_are_rejected(api_test_environment, param, value):
    client, _ = api_test_environment

    response = client.get(f"/api/neo?start_date=2026-11-10&{param}={value}")

    assert response.status_code == 422


@pytest.mark.parametrize("start_date", ["1900-01-01", "2200-12-31"])
def test_start_date_at_the_limits_of_the_supported_range_is_accepted(api_test_environment, start_date):
    client, _ = api_test_environment

    response = client.get(f"/api/neo?start_date={start_date}")

    assert response.status_code == 200
    assert response.json()["start_date"] == start_date
