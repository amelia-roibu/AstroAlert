from datetime import date, time

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.database.connection import Base, get_db
from app.services.persistence import persist_eclipse_events
from app.schemas.eclipse import EclipseEvent
from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)

@pytest.fixture
def isolated_db(tmp_path):
    database_file = tmp_path / "test_eclipses_api.db"
    engine = create_engine(f"sqlite:///{database_file}")

    Base.metadata.create_all(bind=engine)

    TestingSessionLocal = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
    )

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db

    yield TestingSessionLocal

    app.dependency_overrides.clear()
    Base.metadata.drop_all(bind=engine)
    engine.dispose()

def seed(isolated_db, *events):
    # API-ul citeste doar din baza de date: o populam ca jobul de import
    with isolated_db() as db:
        persist_eclipse_events(db, list(events))


def solar(month, subtype, magnitude, **extra):
    return EclipseEvent(id=f"NASA-SOLAR-2024-{month:02d}-01",
                        name=f"{subtype} eclipse",
                        event_date=date(2024, month, 1),
                        source="NASA Eclipse Web Site",
                        eclipse_type="solar",
                        eclipse_subtype=subtype,
                        magnitude=magnitude,
                        **extra)


def seed_solar_2024(isolated_db):
    seed(isolated_db, solar(4, "total", 1.05), solar(9, "annular", 0.93))


def test_get_solar_eclipses_success(isolated_db):
    seed_solar_2024(isolated_db)

    response = client.get("/api/eclipses/solar?year=2024")

    assert response.status_code == 200
    data = response.json()
    assert data["year"] == 2024
    assert data["total_events"] == 2
    assert data["matched_events"] == 2
    assert data["events"][0]["eclipse_subtype"] == "total"
    assert data["events"][1]["eclipse_subtype"] == "annular"


def test_get_lunar_eclipses_success(isolated_db):
    seed(isolated_db,
         EclipseEvent(id="NASA-LUNAR-2024-03-25",
                      name="Penumbral Lunar Eclipse of 2024 Mar 25",
                      event_date=date(2024, 3, 25),
                      source="NASA Eclipse Web Site",
                      eclipse_type="lunar",
                      eclipse_subtype="penumbral",
                      greatest_eclipse_td=time(7, 13, 59),
                      magnitude=-0.132,
                      saros_number=113,
                      visibility_regions="Americas"))

    data = client.get("/api/eclipses/lunar?year=2024").json()

    assert data["total_events"] == 1
    assert data["matched_events"] == 1
    assert data["events"][0]["eclipse_subtype"] == "penumbral"
    assert data["events"][0]["magnitude"] == -0.132
    assert data["events"][0]["duration"] is None


def test_get_solar_eclipses_invalid_year():
    response = client.get("/api/eclipses/solar?year=2051")
    assert response.status_code == 422


def test_get_lunar_eclipses_invalid_year():
    response = client.get("/api/eclipses/lunar?year=2010")
    assert response.status_code == 422


@pytest.mark.parametrize("kind", ["solar", "lunar"])
@pytest.mark.parametrize("year", [2011, 2050])
def test_supported_year_range_limits_are_accepted(isolated_db, kind, year):
    assert client.get(f"/api/eclipses/{kind}?year={year}").status_code == 200


def test_year_without_imported_data_returns_an_empty_list(isolated_db):
    response = client.get("/api/eclipses/solar?year=2025")

    assert response.status_code == 200
    assert response.json()["total_events"] == 0
    assert response.json()["events"] == []


def test_matched_events_counts_only_filtered_events(isolated_db):
    seed_solar_2024(isolated_db)

    data = client.get("/api/eclipses/solar?year=2024&eclipse_subtype=total").json()

    assert data["total_events"] == 2
    assert data["matched_events"] == 1
    assert len(data["events"]) == 1


def test_eclipse_subtype_is_case_insensitive(isolated_db):
    seed_solar_2024(isolated_db)

    response = client.get("/api/eclipses/solar?year=2024&eclipse_subtype=TOTAL")

    assert response.status_code == 200
    assert response.json()["matched_events"] == 1


@pytest.mark.parametrize("path", [
    "/api/eclipses/solar?year=2024&eclipse_subtype=totl",       # greseala de tipar
    "/api/eclipses/lunar?year=2024&eclipse_subtype=annular",    # nu exista eclipse lunare inelare
    "/api/eclipses/solar?year=2024&eclipse_subtype=penumbral",  # nu exista eclipse solare penumbrale
])
def test_unknown_eclipse_subtype_is_rejected(isolated_db, path):
    response = client.get(path)

    assert response.status_code == 422


def test_min_magnitude_greater_than_max_magnitude_is_rejected(isolated_db):
    response = client.get("/api/eclipses/solar?year=2024&min_magnitude=2&max_magnitude=1")

    assert response.status_code == 422
    assert response.json() == {"detail": "min_magnitude must be less than or equal to max_magnitude"}


def test_equal_min_and_max_magnitude_is_allowed(isolated_db):
    seed_solar_2024(isolated_db)

    response = client.get("/api/eclipses/solar?year=2024&min_magnitude=1.05&max_magnitude=1.05")

    assert response.status_code == 200
    assert response.json()["matched_events"] == 1


def test_database_error_returns_500_without_internal_details(isolated_db, caplog):
    # eroare reala de baza de date: tabelele nu mai exista
    Base.metadata.drop_all(bind=isolated_db.kw["bind"])

    response = client.get("/api/eclipses/solar?year=2024")

    assert response.status_code == 500
    assert response.json() == {"detail": "Could not retrieve eclipse events"}
    assert "no such table" not in response.text
    assert "Database error while retrieving eclipses" in caplog.text
