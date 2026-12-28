# get_current_user si require_role prin HTTP, intr-o aplicatie mica de test: raspunsurile
# exacte 401/403/500/503, utilizatorul salvat si ce ajunge in loguri

import logging
import time

import httpx
import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.auth import dependencies
from app.auth.dependencies import CurrentUser, get_current_user, get_token_validator, require_role
from app.core import config
from app.database.connection import Base, get_db
from app.main import app as public_app
from app.models import User
from auth_helpers import AUDIENCE, ISSUER, JWKS_URL, MISSING, OID, FakeJwks, jwk, make_token, raw_token

NOT_AUTHENTICATED = (401, {"detail": "Not authenticated"}, "Bearer")
INVALID_TOKEN = (401, {"detail": "Invalid or expired token"}, 'Bearer error="invalid_token"')


def seen(response) -> tuple:
    return response.status_code, response.json(), response.headers.get("WWW-Authenticate")


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def expired() -> int:
    return int(time.time()) - 600


@pytest.fixture
def server():
    return FakeJwks(jwk("main"))


@pytest.fixture
def engine(tmp_path):
    test_engine = create_engine(f"sqlite:///{tmp_path / 'auth.db'}")
    Base.metadata.create_all(bind=test_engine)
    yield test_engine
    test_engine.dispose()


@pytest.fixture
def session_factory(engine):
    return sessionmaker(bind=engine, autoflush=False, autocommit=False)


@pytest.fixture
def test_app(session_factory):
    application = FastAPI()

    def to_json(user: CurrentUser) -> dict:
        assert isinstance(user, CurrentUser)
        return {"id": user.id, "oid": user.entra_object_id, "email": user.email, "roles": sorted(user.roles)}

    @application.get("/me")
    def me(user: CurrentUser = Depends(get_current_user)):
        return to_json(user)

    @application.get("/admin")
    def admin_only(user: CurrentUser = Depends(require_role("Admin"))):
        return to_json(user)

    def override_get_db():
        with session_factory() as db:
            yield db

    application.dependency_overrides[get_db] = override_get_db
    return application


@pytest.fixture
def client(server, test_app):
    validator = server.validator()
    test_app.dependency_overrides[get_token_validator] = lambda: validator
    return TestClient(test_app)


def saved_users(session_factory) -> list[tuple]:
    with session_factory() as db:
        return [tuple(row) for row in db.execute(select(User.entra_object_id, User.email).order_by(User.id))]


# utilizatorul curent

def test_first_and_later_requests_return_the_same_user(client, session_factory):
    first = client.get("/me", headers=bearer(make_token()))
    assert first.status_code == 200
    assert first.json() == {"id": first.json()["id"], "oid": OID, "email": "ana@example.com", "roles": ["User"]}

    # acelasi oid scris cu majuscule este acelasi utilizator; emailul nou il inlocuieste pe cel vechi
    second = client.get("/me", headers=bearer(make_token(oid=OID.upper(), email="new@example.com")))
    # un token fara email nu il sterge pe cel salvat
    third = client.get("/me", headers=bearer(make_token(email=MISSING)))
    assert second.json()["id"] == third.json()["id"] == first.json()["id"]
    assert third.json()["email"] == "new@example.com"
    assert saved_users(session_factory) == [(OID, "new@example.com")]


def test_missing_roles_are_enough_for_an_authenticated_user(client):
    response = client.get("/me", headers=bearer(make_token(roles=MISSING)))
    assert (response.status_code, response.json()["roles"]) == (200, [])


def test_unusable_email_does_not_block_the_user(client, session_factory):
    # un surogat izolat nu poate fi scris in baza de date
    assert client.get("/me", headers=bearer(make_token(email="ana\ud800@example.com"))).status_code == 200
    assert saved_users(session_factory) == [(OID, None)]


def test_scheme_is_case_insensitive(client):
    assert client.get("/me", headers={"Authorization": f"bearer {make_token()}"}).status_code == 200


# 401

@pytest.mark.parametrize("path", ["/me", "/admin"])
@pytest.mark.parametrize("headers", [{}, {"Authorization": "Basic YTpi"}, {"Authorization": "Bearer"},
                                     {"Authorization": "eyJhbGciOiJSUzI1NiJ9.e30.c2ln"}],
                         ids=["no header", "basic", "no token", "no scheme"])
def test_missing_credentials(client, session_factory, path, headers):
    assert seen(client.get(path, headers=headers)) == NOT_AUTHENTICATED
    assert saved_users(session_factory) == []


# token-urile care au un rol au Admin: 401 vine inaintea verificarii rolului
REJECTED = {
    "junk": lambda: "junk",
    "nested header": lambda: raw_token(b"[" * 20_000, b"{}"),
    "expired": lambda: make_token(roles=["Admin"], exp=expired()),
    "wrong audience": lambda: make_token(roles=["Admin"], aud="api://other"),
    "wrong issuer": lambda: make_token(roles=["Admin"], iss="https://evil.example.test"),
    "bad signature": lambda: make_token(roles=["Admin"], key="attacker", header={"kid": "main"}),
    "alg none": lambda: make_token(roles=["Admin"], alg="none"),
    "malformed roles": lambda: make_token(roles="Admin"),
    "unknown kid": lambda: make_token(roles=["Admin"], header={"kid": "unknown"}),
}


@pytest.mark.parametrize("path", ["/me", "/admin"])
@pytest.mark.parametrize("build", REJECTED.values(), ids=REJECTED.keys())
def test_rejected_token(client, session_factory, path, build):
    assert seen(client.get(path, headers=bearer(build()))) == INVALID_TOKEN
    assert saved_users(session_factory) == []


def test_non_ascii_token_is_rejected(client):
    headers = {"Authorization": "Bearer \u00e9.\u00e9.\u00e9".encode("latin-1")}
    assert seen(client.get("/me", headers=headers)) == INVALID_TOKEN


# 403

@pytest.mark.parametrize("roles", [MISSING, [], ["User"], ["NotAdmin"], ["admin"], ["Admin "]],
                         ids=["missing", "empty", "User", "NotAdmin", "lowercase", "space"])
def test_admin_route_needs_the_exact_role(client, roles):
    response = client.get("/admin", headers=bearer(make_token(roles=roles)))
    assert (response.status_code, response.json()) == (403, {"detail": "Insufficient permissions"})


@pytest.mark.parametrize("roles", [["Admin"], ["User", "Admin"]], ids=["Admin", "User and Admin"])
def test_admin_route_accepts_an_admin(client, roles):
    response = client.get("/admin", headers=bearer(make_token(roles=roles)))
    assert (response.status_code, response.json()["roles"]) == (200, sorted(roles))


# 503 si 500

@pytest.mark.parametrize("path", ["/me", "/admin"])
def test_unavailable_keys(client, server, session_factory, path):
    server.failure = httpx.ConnectError("connection refused")
    response = client.get(path, headers=bearer(make_token()))
    assert seen(response) == (503, {"detail": "Authentication is temporarily unavailable"}, None)
    assert response.headers["Retry-After"] == "30"
    assert saved_users(session_factory) == []


def test_database_error(client, engine, session_factory, monkeypatch, caplog):
    Base.metadata.drop_all(bind=engine)
    rollbacks = []
    session_class = session_factory.class_
    original = session_class.rollback
    monkeypatch.setattr(session_class, "rollback", lambda db: (rollbacks.append(1), original(db)))

    with caplog.at_level(logging.DEBUG, logger="app"):
        response = client.get("/me", headers=bearer(make_token()))

    assert seen(response) == (500, {"detail": "Could not load the user"}, None)
    assert rollbacks
    assert any(r.name.startswith("app.") and r.levelno >= logging.ERROR for r in caplog.records)
    # textul implicit al erorii SQLAlchemy contine parametrii, deci oid-ul si emailul
    assert OID not in caplog.text and "ana@example.com" not in caplog.text


# configurare

@pytest.fixture
def configure(monkeypatch):
    # validatorul este unul singur pe proces: cache-ul se goleste inainte si dupa test,
    # iar valorile sunt cele de aici, nu cele din .env
    def apply(**settings):
        values = {"AUTH_ISSUER": ISSUER, "AUTH_AUDIENCE": AUDIENCE, "AUTH_JWKS_URL": JWKS_URL, **settings}
        for name, value in values.items():
            monkeypatch.setattr(config, name, value)
        dependencies._build_token_validator.cache_clear()

    yield apply
    dependencies._build_token_validator.cache_clear()


@pytest.mark.parametrize("headers", [{}, bearer("junk")], ids=["no token", "junk token"])
@pytest.mark.parametrize("settings", [{"AUTH_ISSUER": None}, {"AUTH_AUDIENCE": None}, {"AUTH_JWKS_URL": None},
                                      {"AUTH_JWKS_URL": "http://identity.example.test/keys"}],
                         ids=["no issuer", "no audience", "no jwks url", "insecure jwks url"])
def test_missing_or_invalid_configuration(configure, test_app, session_factory, caplog, settings, headers):
    configure(**settings)
    with caplog.at_level(logging.DEBUG, logger="app"):
        response = TestClient(test_app).get("/me", headers=headers)

    assert seen(response) == (503, {"detail": "Authentication is not configured"}, None)
    assert any(r.name.startswith("app.") and r.levelno >= logging.WARNING for r in caplog.records)
    assert saved_users(session_factory) == []


def test_validator_is_built_once_from_the_configuration(configure):
    configure()
    validator = get_token_validator()
    assert (validator.issuer, validator.audience) == (ISSUER, AUDIENCE)
    assert get_token_validator() is validator


# loguri

def test_rejection_reason_is_logged_without_a_traceback(client, caplog):
    with caplog.at_level(logging.DEBUG, logger="app"):
        client.get("/me", headers=bearer(make_token(exp=expired())))
    records = [r for r in caplog.records if r.name.startswith("app.")]
    assert [r.levelname for r in records] == ["INFO"]
    assert not records[0].exc_info


# (cale, claim-uri modificate, kid-ul din token, status asteptat)
LOGGED_REQUESTS = {
    "accepted": ("/me", {}, "leak-kid", 200),
    "forbidden": ("/admin", {}, "leak-kid", 403),
    "expired": ("/me", {"exp": 1}, "leak-kid", 401),
    "wrong issuer": ("/me", {"iss": "https://leak-issuer.example.test"}, "leak-kid", 401),
    "wrong audience": ("/me", {"aud": "leak-audience"}, "leak-kid", 401),
    "bad oid": ("/me", {"oid": "leak-oid"}, "leak-kid", 401),
    "malformed roles": ("/me", {"roles": "leak-role"}, "leak-kid", 401),
    "unknown kid": ("/me", {}, "leak-other-kid", 401),
    "outage": ("/me", {}, "leak-kid", 503),
}


@pytest.mark.parametrize("path, claims, kid, status", LOGGED_REQUESTS.values(), ids=LOGGED_REQUESTS.keys())
def test_logs_never_contain_the_token_or_its_values(client, server, caplog, path, claims, kid, status):
    server.keys = [jwk("leak-kid", key="main")]
    if status == 503:
        server.failure = httpx.ConnectError("connection refused")
    token = make_token(header={"kid": kid}, **{"roles": ["leak-role"], "email": "leak@example.com", **claims})

    with caplog.at_level(logging.DEBUG, logger="app"):
        assert client.get(path, headers=bearer(token)).status_code == status

    assert "leak" not in caplog.text
    assert OID not in caplog.text
    assert not any(segment in caplog.text for segment in token.split("."))


# endpoint-urile publice raman publice

@pytest.mark.parametrize("headers", [{}, bearer("junk")], ids=["no token", "junk token"])
def test_public_endpoints_do_not_need_a_token(configure, session_factory, monkeypatch, headers):
    configure(AUTH_ISSUER=None, AUTH_AUDIENCE=None, AUTH_JWKS_URL=None)

    def override_get_db():
        with session_factory() as db:
            yield db

    monkeypatch.setitem(public_app.dependency_overrides, get_db, override_get_db)
    client = TestClient(public_app)
    for path in ("/", "/health", "/health/ready", "/api/neo", "/api/eclipses/solar?year=2024",
                 "/api/eclipses/lunar?year=2024", "/api/meteor-showers?year=2024", "/api/solar-flares",
                 "/api/cmes"):
        assert client.get(path, headers=headers).status_code == 200, path


def test_only_the_current_user_and_admin_endpoints_require_a_token():
    paths = public_app.openapi()["paths"]
    protected = {path for path, operations in paths.items()
                 if any("security" in operation for operation in operations.values())}
    assert protected == {"/api/me", "/api/admin/ingestion/{source}/run",
                         "/api/admin/ingestion/runs", "/api/admin/ingestion/runs/{run_id}",
                         "/api/subscriptions", "/api/subscriptions/{subscription_id}",
                         "/api/admin/subscriptions", "/api/me/notifications",
                         "/api/subscriptions/{subscription_id}/matching-events"}
