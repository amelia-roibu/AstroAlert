from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database.connection import Base, get_db
from app.jobs import meteor_showers as job
from app.main import app

client = TestClient(app)


@pytest.fixture
def isolated_db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'test_meteor_api.db'}")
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


@pytest.fixture
def seeded(isolated_db):
    # populam baza ca jobul de import
    job.run(isolated_db, first_year=2025, last_year=2027)
    return isolated_db


def codes(response):
    return [event["shower_code"] for event in response.json()["events"]]


def test_year_with_data(seeded):
    response = client.get("/api/meteor-showers?year=2026")

    body = response.json()
    assert response.status_code == 200
    assert (body["year"], body["total_events"], body["matched_events"]) == (2026, 9, 9)
    peaks = [event["peak_at"] for event in body["events"]]
    assert peaks == sorted(peaks)
    assert codes(response)[0] == "QUA"


def test_response_fields(seeded):
    event = client.get("/api/meteor-showers?year=2026").json()["events"][0]

    for field in ("peak_at", "zhr", "dataset_edition", "id", "name", "event_date", "source"):
        assert field in event
    assert event["id"] == "IMO-QUA-2026"
    assert event["dataset_edition"] == "2026"


def test_min_zhr_is_inclusive(seeded):
    response = client.get("/api/meteor-showers?year=2026&min_zhr=100")

    body = response.json()
    assert sorted(codes(response)) == ["GEM", "PER"]
    assert (body["total_events"], body["matched_events"]) == (9, 2)


def test_min_zhr_above_all(seeded):
    body = client.get("/api/meteor-showers?year=2026&min_zhr=151").json()

    assert (body["total_events"], body["matched_events"], body["events"]) == (9, 0, [])


def test_min_zhr_zero_keeps_all(seeded):
    assert client.get("/api/meteor-showers?year=2026&min_zhr=0").json()["matched_events"] == 9


@pytest.mark.parametrize("year", [2011, 2050])
def test_boundary_years_are_accepted(seeded, year):
    assert client.get(f"/api/meteor-showers?year={year}").status_code == 200


@pytest.mark.parametrize("query", ["year=2010", "year=2051", "year=2026&min_zhr=-1", "min_zhr=10", "year=abc"])
def test_invalid_parameters(seeded, query):
    assert client.get(f"/api/meteor-showers?{query}").status_code == 422


def test_year_without_data_is_empty(isolated_db):
    response = client.get("/api/meteor-showers?year=2026")

    assert response.status_code == 200
    assert response.json() == {"year": 2026, "total_events": 0, "matched_events": 0, "events": []}


def test_quadrantids_only_in_their_peak_year(seeded):
    for year in (2025, 2026, 2027):
        found = client.get(f"/api/meteor-showers?year={year}").json()["events"]
        qua = [e for e in found if e["shower_code"] == "QUA"]
        assert len(qua) == 1
        assert qua[0]["peak_at"].startswith(str(year))


def test_database_error_returns_500(isolated_db, caplog):
    Base.metadata.drop_all(bind=isolated_db.kw["bind"])

    response = client.get("/api/meteor-showers?year=2026")

    assert response.status_code == 500
    assert response.json() == {"detail": "Could not retrieve meteor shower events"}
    assert "no such table" not in response.text
    assert "Database error while retrieving meteor showers" in caplog.text


def test_router_does_not_use_nasa_modules():
    import app.routers.meteor_showers as module
    source = Path(module.__file__).read_text(encoding="utf-8")
    assert "nasa" not in source.lower()
