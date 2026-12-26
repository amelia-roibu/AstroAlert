# unelte comune pentru testele abonamentelor: baza SQLite temporara in fisier, trei utilizatori
# existenti si clienti HTTP cu token-uri semnate. testele importa explicit fixture-urile

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, insert, select, text
from sqlalchemy.orm import sessionmaker

import app.main
from app.auth.dependencies import get_token_validator
from app.database.connection import Base, enable_foreign_keys, get_db
from app.models import User
from auth_helpers import OID, OTHER_OID, FakeJwks, jwk, make_token

URL = "/api/subscriptions"
ADMIN_URL = "/api/admin/subscriptions"
MAX_ID = 2_147_483_647
LIMIT = 20

ANA, BEN, ADMIN = 1, 2, 3
CLAIMS = {ANA: {"oid": OID, "email": "ana@example.com", "roles": ["User"]},
          BEN: {"oid": OTHER_OID, "email": "ben@example.com", "roles": ["User"]},
          ADMIN: {"oid": "b7c8d9e0-1111-4222-8333-444455556666", "email": "admin@example.com",
                  "roles": ["Admin"]}}

# criteriile fiecarui tip, cu o valoare valida
CRITERIA = {"NEO": {"hazardous_only": True, "max_distance_km": 5_000_000.0, "min_diameter_km": 0.1},
            "SOLAR_FLARE": {"min_flare_class": "M1.5"},
            "CME": {"min_cme_speed_km_s": 800.0},
            "ECLIPSE": {"eclipse_type": "solar", "eclipse_subtype": "total", "visibility_region": "Europe",
                        "min_magnitude": 0.9},
            "METEOR_SHOWER": {"min_zhr": 50}}
TRIGGERS = {"NEO": "on_appearance", "SOLAR_FLARE": "on_appearance", "CME": "on_appearance",
            "ECLIPSE": "reminder", "METEOR_SHOWER": "reminder"}
TYPES = list(CRITERIA)
REMINDERS = [name for name, trigger in TRIGGERS.items() if trigger == "reminder"]
ALL_CRITERIA = {name: value for criteria in CRITERIA.values() for name, value in criteria.items()}
OBJECT_KEYS = {"id", "event_type", "trigger", "remind_days_before", "is_active", "created_at",
               "updated_at", *ALL_CRITERIA}


def auth(user: int = ANA, **claims) -> dict:
    return {"Authorization": f"Bearer {make_token(**{**CLAIMS[user], **claims})}"}


def expected_object(event_type: str, **values) -> dict:
    # tot ce contine raspunsul, fara id si momente
    return {**dict.fromkeys(ALL_CRITERIA), "event_type": event_type, "trigger": TRIGGERS[event_type],
            "remind_days_before": 7 if event_type in REMINDERS else None, "is_active": True, **values}


def without_metadata(body: dict) -> dict:
    return {name: value for name, value in body.items() if name not in {"id", "created_at", "updated_at"}}


def assert_422(response, *fields: str) -> None:
    # forma de lista a FastAPI, cu eroarea langa campul gresit
    assert response.status_code == 422, response.text
    details = response.json()["detail"]
    assert details and all({"loc", "msg", "type"} <= set(item) for item in details)
    if fields:
        assert {tuple(item["loc"]) for item in details} == {("body", field) for field in fields}


@pytest.fixture
def sqlite_timeout() -> float:
    # suprascris in testele cu baza blocata, ca sa nu astepte cele 5 s implicite
    return 5


@pytest.fixture
def engine(tmp_path, sqlite_timeout):
    test_engine = create_engine(f"sqlite:///{(tmp_path / 'subscriptions.db').as_posix()}",
                                connect_args={"check_same_thread": False, "timeout": sqlite_timeout})
    event.listen(test_engine, "connect", enable_foreign_keys)
    # fara asteptarea discului la fiecare commit; blocajele raman aceleasi
    event.listen(test_engine, "connect", lambda dbapi, record: dbapi.execute("PRAGMA synchronous=OFF").close())
    Base.metadata.create_all(bind=test_engine)
    with test_engine.begin() as connection:
        # o data veche, ca orice modificare a lui updated_at sa fie vizibila
        connection.execute(insert(User), [
            {"id": user, "entra_object_id": claims["oid"], "email": claims["email"]}
            for user, claims in CLAIMS.items()])
        connection.execute(text("UPDATE users SET created_at = '2020-01-01 00:00:00.000000', "
                                "updated_at = '2020-01-01 00:00:00.000000'"))
    yield test_engine
    test_engine.dispose()


@pytest.fixture
def api(engine, monkeypatch):
    # api(user) = un client autentificat ca acel utilizator, in aplicatia reala
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    def override_get_db():
        with session_factory() as db:
            yield db

    application = app.main.app
    validator = FakeJwks(jwk("main")).validator()
    monkeypatch.setitem(application.dependency_overrides, get_db, override_get_db)
    monkeypatch.setitem(application.dependency_overrides, get_token_validator, lambda: validator)
    return lambda user=ANA, **claims: TestClient(application, headers=auth(user, **claims))


@pytest.fixture
def ana(api):
    return api(ANA)


@pytest.fixture
def add(engine):
    # randuri scrise direct in tabela, fara codul testat
    def add_rows(user: int = ANA, event_type: str = "NEO", count: int = 1, **values) -> list[int]:
        table = Base.metadata.tables["subscriptions"]
        row = {"user_id": user, "event_type": event_type, "trigger": TRIGGERS[event_type], "is_active": True,
               "remind_days_before": 7 if event_type in REMINDERS else None, **values}
        with engine.begin() as connection:
            return [connection.execute(insert(table).values(**row)).inserted_primary_key[0]
                    for _ in range(count)]
    return add_rows


@pytest.fixture
def rows(engine):
    # continutul complet al tabelei, citit pe alta conexiune
    def read(**filters) -> list[dict]:
        table = Base.metadata.tables["subscriptions"]
        with engine.connect() as connection:
            return [dict(row) for row in connection.execute(
                select(table).filter_by(**filters).order_by(table.c.id)).mappings()]
    return read


@pytest.fixture
def user_times(engine):
    def read() -> set:
        with engine.connect() as connection:
            return set(connection.execute(text("SELECT updated_at FROM users")).scalars())
    return read
