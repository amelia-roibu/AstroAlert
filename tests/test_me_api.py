# GET /api/me din aplicatia reala, cu validarea completa a token-ului

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.auth.dependencies import get_token_validator
from app.database.connection import Base, get_db
from app.main import app
from auth_helpers import MISSING, FakeJwks, jwk, make_token


@pytest.fixture
def client(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'me.db'}")
    Base.metadata.create_all(bind=engine)
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    def override_get_db():
        with session_factory() as db:
            yield db

    validator = FakeJwks(jwk("main")).validator()
    monkeypatch.setitem(app.dependency_overrides, get_db, override_get_db)
    monkeypatch.setitem(app.dependency_overrides, get_token_validator, lambda: validator)
    yield TestClient(app)
    engine.dispose()


@pytest.mark.parametrize("claims, expected", [
    ({"roles": ["User", "Admin"]}, {"email": "ana@example.com", "roles": ["Admin", "User"]}),
    ({"roles": MISSING, "email": MISSING}, {"email": None, "roles": []}),
], ids=["email and roles", "neither"])
def test_response_contains_only_the_email_and_the_sorted_roles(client, claims, expected):
    response = client.get("/api/me", headers={"Authorization": f"Bearer {make_token(**claims)}"})
    assert (response.status_code, response.json()) == (200, expected)


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer junk"}], ids=["no token", "junk token"])
def test_a_valid_token_is_required(client, headers):
    assert client.get("/api/me", headers=headers).status_code == 401
