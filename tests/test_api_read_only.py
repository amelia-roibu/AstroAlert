# API-ul citeste doar din baza de date: nicio cerere GET nu are voie sa contacteze NASA

import ast
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.services.nasa as nasa
import app.services.nasa_donki as nasa_donki
import app.services.nasa_eclipses as nasa_eclipses
from app.auth.dependencies import CurrentUser, get_current_user
from app.database.connection import Base, get_db
from app.main import app
from app.models import IngestionRun, Subscription, User

ROUTERS_DIR = Path(__file__).resolve().parents[1] / "app" / "routers"


def imported_modules(path: Path) -> set[str]:
    modules = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            modules.add(node.module or "")
            modules.update(f"{node.module}.{alias.name}" for alias in node.names)
    return modules


def test_routers_do_not_import_nasa_services_or_the_api_key():
    for path in ROUTERS_DIR.glob("*.py"):
        for module in imported_modules(path):
            assert not module.startswith("app.services.nasa"), f"{path.name} imports {module}"
            assert module != "app.core.config.NASA_API_KEY", f"{path.name} imports the API key"


def get_endpoints() -> list[str]:
    # din schema OpenAPI, ca sa includa si rutele din routere
    return [path for path, operations in app.openapi()["paths"].items() if "get" in operations]


def test_every_get_endpoint_works_without_contacting_nasa(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("the API must not contact NASA")

    monkeypatch.setattr(nasa.httpx, "Client", forbidden)
    monkeypatch.setattr(nasa_eclipses.httpx, "Client", forbidden)
    monkeypatch.setattr(nasa_donki.httpx, "Client", forbidden)

    engine = create_engine(f"sqlite:///{tmp_path / 'readonly.db'}")
    Base.metadata.create_all(bind=engine)
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    # rularea citita de endpoint-ul de detalii
    with session_factory() as db:
        db.add(IngestionRun(id=1, source="neo", status="requested", requested_at=datetime(2026, 12, 24)))
        # abonamentul utilizatorului simulat mai jos
        db.add(User(id=1, entra_object_id="oid"))
        db.flush()
        db.add(Subscription(id=1, user_id=1, event_type="NEO", trigger="on_appearance", is_active=True))
        db.commit()

    def override_get_db():
        with session_factory() as db:
            yield db

    app.dependency_overrides[get_db] = override_get_db
    # endpoint-urile protejate sunt verificate cu un admin deja autentificat
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(1, "oid", None, frozenset({"Admin"}))
    try:
        client = TestClient(app)
        paths = get_endpoints()
        assert {"/", "/health", "/health/ready", "/api/neo", "/api/eclipses/solar", "/api/eclipses/lunar",
                "/api/meteor-showers", "/api/solar-flares", "/api/cmes", "/api/me",
                "/api/admin/ingestion/runs", "/api/admin/ingestion/runs/{run_id}",
                "/api/subscriptions", "/api/subscriptions/{subscription_id}", "/api/admin/subscriptions"} <= set(paths)
        for path in paths:
            # endpoint-urile pe an au parametrul year obligatoriu
            query = "?year=2024" if path.startswith(("/api/eclipses", "/api/meteor-showers")) else ""
            response = client.get(path.replace("{run_id}", "1").replace("{subscription_id}", "1") + query)
            assert response.status_code == 200, path
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
