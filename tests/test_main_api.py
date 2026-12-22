import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database.connection import get_db
from app.main import app

client = TestClient(app)


@pytest.fixture
def use_database():
    # inlocuieste baza de date a API-ului cu cea de la calea data
    engines = []

    def _use(path):
        engine = create_engine(f"sqlite:///{path.as_posix()}")
        engines.append(engine)

        def override_get_db():
            with sessionmaker(bind=engine)() as db:
                yield db

        app.dependency_overrides[get_db] = override_get_db

    yield _use
    app.dependency_overrides.clear()
    for engine in engines:
        engine.dispose()


def test_home():
    response = client.get("/")

    assert response.status_code == 200
    assert response.json() == {"message": "Welcome to AstroAlert!"}


def test_health_check():
    # folosit de monitorizarea din Azure (availability test pe /health)
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "healthy",
                               "application": "AstroAlert",
                               "version": "0.1.0"}


def test_readiness_with_a_working_database(use_database, tmp_path):
    use_database(tmp_path / "ready.db")

    response = client.get("/health/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "ready"}


def test_readiness_with_a_broken_database(use_database, tmp_path, caplog):
    # eroare reala de conectare: folderul bazei de date nu exista
    use_database(tmp_path / "missing" / "broken.db")

    response = client.get("/health/ready")

    assert response.status_code == 503
    # detaliile tehnice ajung doar in log, nu si la client
    assert response.json() == {"detail": "Database is not available"}
    assert "Readiness check failed" in caplog.text
    assert "unable to open database file" in caplog.text
    # /health nu depinde de baza de date
    assert client.get("/health").status_code == 200


@pytest.mark.parametrize("method, path", [("GET", "/events"),
                                          ("GET", "/events/NEO-001"),
                                          ("POST", "/alerts")])
def test_placeholder_endpoints_are_removed(method, path):
    response = client.request(method, path)

    assert response.status_code == 404
