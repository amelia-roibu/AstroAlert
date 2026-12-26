# GET /api/admin/subscriptions: doar Admin, doar citire, fara date personale

import logging

import pytest
from fastapi.testclient import TestClient

from app.database.connection import Base
from app.main import app
from auth_helpers import MISSING
from subscription_helpers import (ADMIN, ADMIN_URL, ANA, BEN, CLAIMS, CRITERIA, MAX_ID, OBJECT_KEYS,  # noqa: F401
                                  add, api, auth, engine, expected_object, rows, sqlite_timeout, without_metadata)


@pytest.fixture
def admin(api):
    return api(ADMIN)


@pytest.fixture
def six(add):
    # id-urile 1..6
    for user, event_type, active in [(ANA, "NEO", True), (BEN, "NEO", False), (ANA, "ECLIPSE", False),
                                     (BEN, "CME", True), (ANA, "NEO", False), (ADMIN, "NEO", True)]:
        add(user, event_type, is_active=active)


@pytest.mark.parametrize("query", ["", "?limit=0", "?user_id=0", "?event_type=mars", "?is_active=x"])
@pytest.mark.parametrize("headers, status", [
    ({}, 401), ({"Authorization": "Bearer junk"}, 401), (auth(ANA), 403), (auth(ANA, roles=MISSING), 403),
    (auth(ANA, roles=["admin"]), 403),
], ids=["anonymous", "junk", "user", "no roles", "lowercase admin"])
def test_refused_before_validation(api, six, query, headers, status):
    response = TestClient(app).get(ADMIN_URL + query, headers=headers)
    assert response.status_code == status
    assert ("WWW-Authenticate" in response.headers) == (status == 401)
    assert "subscriptions" not in response.json()


@pytest.mark.parametrize("query, expected, total", [
    ("", [6, 5, 4, 3, 2, 1], 6),
    (f"user_id={ANA}", [5, 3, 1], 3),
    (f"user_id={ADMIN}", [6], 1),
    ("user_id=999", [], 0), (f"user_id={MAX_ID}", [], 0),
    ("event_type=NEO", [6, 5, 2, 1], 4),
    ("is_active=true", [6, 4, 1], 3), ("is_active=false", [5, 3, 2], 3),
    ("event_type=NEO&is_active=false", [5, 2], 2),
    (f"user_id={ANA}&event_type=NEO", [5, 1], 2),
    (f"user_id={ANA}&is_active=false", [5, 3], 2),
    (f"user_id={ANA}&event_type=NEO&is_active=false", [5], 1),
    ("event_type=NEO&limit=2", [6, 5], 4), ("event_type=NEO&limit=2&offset=2", [2, 1], 4),
    ("event_type=NEO&limit=2&offset=4", [], 4),
])
def test_filters_order_total_and_paging(admin, six, query, expected, total):
    response = admin.get(f"{ADMIN_URL}?{query}")
    body = response.json()
    paging = dict(part.split("=") for part in query.split("&") if part.startswith(("limit", "offset")))

    assert response.status_code == 200
    assert set(body) == {"total_subscriptions", "limit", "offset", "subscriptions"}
    assert [item["id"] for item in body["subscriptions"]] == expected
    assert body["total_subscriptions"] == total
    assert (body["limit"], body["offset"]) == (int(paging.get("limit", 50)), int(paging.get("offset", 0)))


def test_objects_show_the_owner_id_but_no_personal_data(admin, add):
    for user, event_type in [(ANA, "NEO"), (BEN, "ECLIPSE")]:
        add(user, event_type, **CRITERIA[event_type])
    response = admin.get(ADMIN_URL)
    second, first = response.json()["subscriptions"]

    assert set(first) == set(second) == OBJECT_KEYS | {"user_id"}
    assert without_metadata(first) == {"user_id": ANA, **expected_object("NEO", **CRITERIA["NEO"])}
    assert without_metadata(second) == {"user_id": BEN, **expected_object("ECLIPSE", **CRITERIA["ECLIPSE"])}
    for claims in CLAIMS.values():
        assert claims["oid"] not in response.text and claims["email"] not in response.text
    assert "email" not in response.text and "entra" not in response.text


@pytest.mark.parametrize("query, status", [
    ("limit=1", 200), ("limit=200", 200), ("limit=0", 422), ("limit=201", 422),
    ("offset=0", 200), (f"offset={MAX_ID}", 200), ("offset=-1", 422), (f"offset={MAX_ID + 1}", 422),
    ("user_id=1", 200), ("user_id=0", 422), ("user_id=-1", 422), (f"user_id={MAX_ID + 1}", 422),
    (f"user_id={'9' * 30}", 422), ("user_id=x", 422), ("user_id=", 422),
    ("event_type=neo", 422), ("event_type=", 422), ("is_active=maybe", 422),
])
def test_parameter_limits(admin, query, status):
    assert admin.get(f"{ADMIN_URL}?{query}").status_code == status


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_the_route_is_read_only(admin, six, rows, method):
    stored = rows()
    assert admin.request(method, ADMIN_URL, json={"event_type": "NEO"}).status_code == 405
    # nici un abonament anume nu poate fi atins de aici
    assert admin.request(method, f"{ADMIN_URL}/1", json={}).status_code in (404, 405)
    assert rows() == stored


def test_database_error_is_hidden(admin, engine, caplog):
    Base.metadata.tables["subscriptions"].drop(engine)
    with caplog.at_level(logging.DEBUG, logger="app"):
        response = admin.get(f"{ADMIN_URL}?user_id=2")
    assert (response.status_code, response.json()) == (500, {"detail": "Could not retrieve the subscriptions"})
    assert any(r.levelno >= logging.ERROR for r in caplog.records) and "[parameters:" not in caplog.text
    assert engine.pool.checkedout() == 0
