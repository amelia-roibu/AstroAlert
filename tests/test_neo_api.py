from datetime import date, datetime, timezone
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.main import app
from app.database.connection import Base, get_db
from app.models import Asteroid, AstronomicalEvent, NeoApproach
import app.routers.neo as neo_router
import app.services.nasa as nasa_service

@pytest.fixture
def api_test_environment(tmp_path, monkeypatch):
    # baza de date temporara, izolata de baza reala
    database_file = tmp_path / "test_api.db"
    test_engine = create_engine(f"sqlite:///{database_file}")

    Base.metadata.create_all(bind=test_engine)

    TestingSessionLocal = sessionmaker(bind=test_engine,
                                        autoflush=False,
                                        autocommit=False,)

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db

    # simulam existenta cheii API
    monkeypatch.setattr(neo_router, "NASA_API_KEY", "test-api-key")

    # raspuns NASA simulat
    nasa_data = {
        "near_earth_objects": {
            "2026-11-10": [
                {
                    "id": "12345",
                    "name": "Asteroid Alpha",
                    "is_potentially_hazardous_asteroid": True,
                    "estimated_diameter": {
                        "kilometers": {
                            "estimated_diameter_min": 0.3,
                            "estimated_diameter_max": 0.7,
                        }
                    },
                    "close_approach_data": [
                        {
                            "epoch_date_close_approach": 1794564000000,
                            "close_approach_date": "2026-11-10",
                            "miss_distance": {
                                "kilometers": "5000000"
                            },
                            "relative_velocity": {
                                "kilometers_per_hour": "30000"
                            },
                            "orbiting_body": "Earth",
                        }
                    ],
                }
            ]
        }
    }

    class FakeResponse:
        def raise_for_status(self):
            pass

        def json(self):
            return nasa_data

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def get(self, *args, **kwargs):
            return FakeResponse()

    # inlocuim clientul HTTP real cu cel simulat
    monkeypatch.setattr(nasa_service.httpx, "Client", FakeClient)

    client = TestClient(app)

    yield client, TestingSessionLocal

    app.dependency_overrides.clear()
    Base.metadata.drop_all(bind=test_engine)
    test_engine.dispose()

def test_get_neo_endpoint_and_persist_data(api_test_environment):
    client, TestingSessionLocal = api_test_environment

    response = client.get("/api/neo?start_date=2026-11-10")

    # verificam răspunsul HTTP
    assert response.status_code == 200

    data = response.json()

    assert data["start_date"] == "2026-11-10"
    assert data["total_events"] == 1
    assert data["matched_events"] == 1
    assert len(data["events"]) == 1

    assert data["events"][0]["name"] == "Asteroid Alpha"
    assert data["events"][0]["is_potentially_hazardous"] is True

    # verificam daca datele au ajuns in baza de date
    db = TestingSessionLocal()

    try:
        assert db.query(Asteroid).count() == 1
        assert db.query(AstronomicalEvent).count() == 1
        assert db.query(NeoApproach).count() == 1
    finally:
        db.close()

def test_get_neo_endpoint_when_nasa_is_unavailable(api_test_environment, monkeypatch):
    client, TestingSessionLocal = api_test_environment

    # simulam o problema de retea: NASA nu poate fi contactat
    class UnreachableClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def get(self, *args, **kwargs):
            raise nasa_service.httpx.ConnectError("connection refused")

    monkeypatch.setattr(nasa_service.httpx, "Client", UnreachableClient)

    response = client.get("/api/neo?start_date=2026-11-10")

    assert response.status_code == 503
    assert response.json() == {"detail": "NASA API is currently unavailable"}

    # nu trebuie salvat nimic in baza de date
    db = TestingSessionLocal()

    try:
        assert db.query(AstronomicalEvent).count() == 0
    finally:
        db.close()


def test_matched_events_counts_only_filtered_events(api_test_environment):
    client, _ = api_test_environment

    # apropierea simulata este la 5.000.000 km, deci filtrul o exclude
    data = client.get("/api/neo?start_date=2026-11-10&max_distance_km=1000").json()

    assert data["total_events"] == 1
    assert data["matched_events"] == 0
    assert data["events"] == []


def test_default_start_date_is_the_current_utc_date(api_test_environment, monkeypatch):
    client, _ = api_test_environment

    # 30 iunie 2030, 23:30 UTC = 1 iulie, 02:30 ora Romaniei;
    # NASA lucreaza pe zile UTC, deci ziua implicita trebuie sa fie 30 iunie;
    # data e departe de ziua rularii, ca testul sa nu treaca din coincidenta
    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2030, 6, 30, 23, 30, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr(neo_router, "datetime", FixedClock)

    requested_params = []

    class RecordingClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def get(self, url, params=None, **kwargs):
            requested_params.append(params)
            return nasa_service.httpx.Response(200, json={"near_earth_objects": {}},
                                               request=nasa_service.httpx.Request("GET", url))

    monkeypatch.setattr(nasa_service.httpx, "Client", RecordingClient)

    response = client.get("/api/neo")

    assert response.status_code == 200
    assert response.json()["start_date"] == "2030-06-30"
    assert requested_params[0]["start_date"] == "2030-06-30"


def test_database_error_returns_500_without_internal_details(api_test_environment, caplog):
    client, TestingSessionLocal = api_test_environment
    # eroare reala de baza de date: tabelele nu mai exista
    Base.metadata.drop_all(bind=TestingSessionLocal.kw["bind"])

    response = client.get("/api/neo?start_date=2026-11-10")

    assert response.status_code == 500
    assert response.json() == {"detail": "Could not save astronomical events"}
    # detaliile tehnice ajung doar in log, nu si la client
    assert "no such table" not in response.text
    assert "Database error while persisting NEO events" in caplog.text


def test_missing_api_key_returns_500(api_test_environment, monkeypatch):
    client, _ = api_test_environment
    monkeypatch.setattr(neo_router, "NASA_API_KEY", None)

    response = client.get("/api/neo?start_date=2026-11-10")

    assert response.status_code == 500
    assert response.json() == {"detail": "NASA API key is not configured"}


# clientul HTTP real, retinut inainte ca fixture-ul sa-l inlocuiasca
REAL_HTTPX_CLIENT = nasa_service.httpx.Client


@pytest.mark.parametrize("nasa_status", [400, 429, 500])
def test_nasa_error_status_returns_502(api_test_environment, monkeypatch, nasa_status):
    client, _ = api_test_environment
    transport = nasa_service.httpx.MockTransport(lambda request: nasa_service.httpx.Response(nasa_status))
    monkeypatch.setattr(nasa_service.httpx, "Client", lambda **kwargs: REAL_HTTPX_CLIENT(transport=transport, **kwargs))

    response = client.get("/api/neo?start_date=2026-11-10")

    assert response.status_code == 502
    assert response.json() == {"detail": "NASA API returned an error"}


@pytest.mark.parametrize("start_date", ["1899-12-31", "2201-01-01"])
def test_start_date_outside_the_nasa_data_range_is_rejected(api_test_environment, monkeypatch, start_date):
    client, _ = api_test_environment
    requests = []
    monkeypatch.setattr(nasa_service.httpx, "Client", lambda *args, **kwargs: requests.append(1))

    response = client.get(f"/api/neo?start_date={start_date}")

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["query", "start_date"]
    # o cerere invalida nu ajunge la NASA
    assert requests == []


@pytest.mark.parametrize("start_date", ["1900-01-01", "2200-12-31"])
def test_start_date_at_the_limits_of_the_nasa_data_range_is_accepted(api_test_environment, start_date):
    client, _ = api_test_environment

    response = client.get(f"/api/neo?start_date={start_date}")

    assert response.status_code == 200
    assert response.json()["start_date"] == start_date
