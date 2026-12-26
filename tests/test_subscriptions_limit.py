# limita de 20 de abonamente active, cererile simultane, baza blocata si erorile de scriere,
# prin rutele HTTP reale, pe o baza SQLite in fisier, cu conexiuni separate

import logging
import sqlite3
import threading
import time
from collections import namedtuple
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, text
from sqlalchemy.exc import OperationalError

import app.database.connection as connection
from app.main import app
from subscription_helpers import (ANA, BEN, LIMIT, URL, add, ana, api, assert_422, auth, engine,  # noqa: F401
                                  rows, sqlite_timeout, user_times)

LIMIT_REACHED = (409, {"detail": "At most 20 active subscriptions are allowed"})
SAVE_FAILED = (500, {"detail": "Could not save the subscription"})
DELETE_FAILED = (500, {"detail": "Could not delete the subscription"})
NEO = {"event_type": "NEO"}


def result(response) -> tuple:
    return response.status_code, response.json()


@pytest.fixture
def active(rows):
    return lambda user=ANA: len(rows(user_id=user, is_active=True))


# --- limita, cu cereri succesive

def test_the_service_limit_is_the_documented_one():
    from app.services.subscriptions import MAX_ACTIVE_SUBSCRIPTIONS
    assert MAX_ACTIVE_SUBSCRIPTIONS == LIMIT


def test_twenty_can_be_created_and_the_next_one_is_refused(ana, active, rows):
    # tipurile se numara impreuna
    types = ["NEO", "SOLAR_FLARE", "CME", "ECLIPSE", "METEOR_SHOWER"] * 4
    assert [ana.post(URL, json={"event_type": name}).status_code for name in types] == [201] * LIMIT
    stored = rows()
    assert len(stored) == active() == LIMIT
    for name in types[:5]:
        assert result(ana.post(URL, json={"event_type": name})) == LIMIT_REACHED
    assert rows() == stored


def test_inactive_subscriptions_do_not_count(ana, add, active):
    add(count=30, is_active=False)
    add(count=LIMIT - 1)
    assert ana.post(URL, json=NEO).status_code == 201
    assert result(ana.post(URL, json=NEO)) == LIMIT_REACHED
    assert active() == LIMIT


def test_reactivation_over_the_limit_is_refused_and_applies_nothing(ana, add, rows):
    add(count=LIMIT)
    [inactive] = add(is_active=False)
    stored = rows()
    for body in ({"is_active": True}, {"is_active": True, "max_distance_km": 5}):
        assert result(ana.patch(f"{URL}/{inactive}", json=body)) == LIMIT_REACHED
        assert rows() == stored
    # fara reactivare, modificarea ramane permisa
    assert ana.patch(f"{URL}/{inactive}", json={"max_distance_km": 5}).status_code == 200
    assert ana.patch(f"{URL}/{inactive}", json={"is_active": False}).status_code == 200


@pytest.mark.parametrize("free", ["deactivate", "delete"])
@pytest.mark.parametrize("use", ["create", "reactivate"])
def test_a_freed_place_can_be_used_once(ana, add, active, free, use):
    first, *_ = add(count=LIMIT)
    waiting = add(count=2, is_active=False)

    def take(i):
        if use == "create":
            return ana.post(URL, json=NEO)
        return ana.patch(f"{URL}/{waiting[i]}", json={"is_active": True})

    assert result(take(0)) == LIMIT_REACHED
    freed = (ana.delete(f"{URL}/{first}") if free == "delete"
             else ana.patch(f"{URL}/{first}", json={"is_active": False}))
    assert freed.is_success and active() == LIMIT - 1
    assert take(0).is_success
    assert result(take(1)) == LIMIT_REACHED
    assert active() == LIMIT


def test_an_active_subscription_can_be_changed_at_the_limit(ana, add, active):
    first, *_ = add(count=LIMIT)
    for body in ({"max_distance_km": 5}, {"is_active": True}, {"is_active": True, "hazardous_only": True}, {}):
        assert ana.patch(f"{URL}/{first}", json=body).status_code == 200
    assert active() == LIMIT


def test_active_is_compared_with_equals(ana, add, engine):
    # "is_active IS 1" merge in SQLite, dar nu este SQL valid pentru SQL Server
    add()
    statements = []
    event.listen(engine, "before_cursor_execute", lambda conn, cursor, statement, *_: statements.append(statement))
    assert ana.post(URL, json=NEO).status_code == 201
    for value in ("true", "false"):
        assert ana.get(f"{URL}?is_active={value}").status_code == 200
    filters = [" ".join(sql.split()) for sql in statements if "WHERE" in sql and "is_active" in sql.split("WHERE")[1]]
    assert len(filters) == 5 and all("is_active = " in sql for sql in filters)


def test_users_have_independent_limits(ana, api, add, active):
    add(ANA, count=LIMIT)
    [bens] = add(BEN, is_active=False)
    ben = api(BEN)
    assert ben.patch(f"{URL}/{bens}", json={"is_active": True}).status_code == 200
    assert ben.post(URL, json=NEO).status_code == 201
    assert result(ana.post(URL, json=NEO)) == LIMIT_REACHED
    assert (active(ANA), active(BEN)) == (LIMIT, 2)


def test_an_invalid_request_at_the_limit_is_still_a_validation_error(ana, add):
    add(count=LIMIT)
    [inactive] = add(is_active=False)
    assert_422(ana.post(URL, json={**NEO, "min_zhr": 1}), "min_zhr")
    assert_422(ana.patch(f"{URL}/{inactive}", json={"is_active": True, "min_zhr": 1}), "min_zhr")


# --- cereri simultane

request_name = ContextVar("request_name", default=None)


async def named_app(scope, receive, send):
    # numele cererii ajunge, prin context, si in firele in care ruleaza dependentele si ruta
    request_name.set(dict(scope["headers"]).get(b"x-request-name", b"").decode() or None)
    await app(scope, receive, send)


Request = namedtuple("Request", "method url body")
Entry = namedtuple("Entry", "request kind connection")


class Race:
    """Runs the requests at the same time and keeps the first write waiting for the other requests.

    O cerere "intra" la prima ei comanda SQL de dupa autentificare. Prima cerere care vrea sa scrie in
    subscriptions asteapta intai ca toate sa fie intrate, apoi, cel mult HOLD secunde, ca toate celelalte
    sa ajunga si ele la scriere. Fara serializare ajung toate, deci toate au numarat inainte de orice
    scriere si limita e depasita sigur. Cu serializare, celelalte stau la blocajul bazei, asteptarea
    expira si nimic nu se strica.
    """
    HOLD = 0.6

    def __init__(self, engine):
        self.engine = engine
        self.condition = threading.Condition()
        self.log: list[Entry] = []
        self.count = 0

    def names(self, kind: str) -> set[str]:
        return {entry.request for entry in self.log if entry.kind == kind}

    def record(self, kind, conn):
        self.log.append(Entry(request_name.get(), kind, id(conn.connection.dbapi_connection)))
        self.condition.notify_all()

    def before_statement(self, conn, cursor, statement, parameters, context, executemany):
        name = request_name.get()
        sql = " ".join(statement.split()).lower()
        if name is None or (sql.startswith("select") and " users" in sql and "subscriptions" not in sql):
            return  # autentificarea
        with self.condition:
            if name not in self.names("enter"):
                self.record("enter", conn)
            if sql.startswith(("insert into subscriptions", "update subscriptions", "delete from subscriptions")):
                self.record("write", conn)
                self.condition.wait_for(lambda: len(self.names("enter")) == self.count, timeout=10)
                self.condition.wait_for(lambda: len(self.names("write") | self.names("done")) == self.count,
                                        timeout=self.HOLD)

    def before_commit(self, conn):
        with self.condition:
            if request_name.get() in self.names("write"):
                self.record("commit", conn)

    def send(self, item):
        name, request = item
        response = TestClient(named_app, headers={**auth(ANA), "X-Request-Name": name}).request(
            request.method, request.url, json=request.body)
        with self.condition:
            self.log.append(Entry(name, "done", None))
            self.condition.notify_all()
        return response

    def run(self, *requests: Request) -> list:
        self.count = len(requests)
        event.listen(self.engine, "before_cursor_execute", self.before_statement)
        event.listen(self.engine, "commit", self.before_commit)
        try:
            with ThreadPoolExecutor(self.count) as pool:
                responses = list(pool.map(self.send, [(f"r{i}", r) for i, r in enumerate(requests)]))
        finally:
            event.remove(self.engine, "before_cursor_execute", self.before_statement)
            event.remove(self.engine, "commit", self.before_commit)
        self.assert_overlap()
        return responses

    def assert_overlap(self):
        # toate cererile erau deja in serviciu, pe conexiuni diferite, inainte de primul commit al unei scrieri
        kinds = [entry.kind for entry in self.log]
        assert "commit" in kinds, "no request has written anything"
        entered = [entry for entry in self.log[:kinds.index("commit")] if entry.kind == "enter"]
        assert len(entered) == self.count, "the requests did not overlap"
        assert len({entry.connection for entry in entered}) == self.count, "the requests shared a connection"


@pytest.fixture
def race(ana, engine):
    return Race(engine)


def create() -> Request:
    return Request("POST", URL, NEO)


def patch(subscription_id: int, **body) -> Request:
    return Request("PATCH", f"{URL}/{subscription_id}", body)


def assert_one_place_was_taken(responses, success: set[int]):
    [winner] = [r for r in responses if r.is_success]
    assert winner.status_code in success
    assert [result(r) for r in responses if r is not winner] == [LIMIT_REACHED] * (len(responses) - 1)


def test_two_simultaneous_creates_for_the_last_place(race, add, active, rows):
    add(count=LIMIT - 1)
    assert_one_place_was_taken(race.run(create(), create()), {201})
    assert active() == len(rows()) == LIMIT


def test_simultaneous_create_and_reactivation_for_the_last_place(race, add, active):
    add(count=LIMIT - 1)
    [inactive] = add(is_active=False)
    assert_one_place_was_taken(race.run(create(), patch(inactive, is_active=True)), {200, 201})
    assert active() == LIMIT


def test_two_simultaneous_reactivations_for_the_last_place(race, add, active, rows):
    add(count=LIMIT - 1)
    first, second = add(count=2, is_active=False)
    responses = race.run(patch(first, is_active=True), patch(second, is_active=True))
    assert_one_place_was_taken(responses, {200})
    assert active() == LIMIT and len(rows()) == LIMIT + 1


def test_simultaneous_reactivations_of_the_same_subscription_take_one_place(race, add, active):
    add(count=LIMIT - 1)
    [inactive] = add(is_active=False)
    responses = race.run(patch(inactive, is_active=True), patch(inactive, is_active=True))
    assert [r.status_code for r in responses] == [200, 200]
    assert active() == LIMIT


def test_eight_simultaneous_creates_for_three_places(race, add, active, rows):
    add(count=LIMIT - 3)
    responses = race.run(*[create()] * 8)
    assert sorted(r.status_code for r in responses) == [201] * 3 + [409] * 5
    assert {str(r.json()) for r in responses if r.status_code == 409} == {str(LIMIT_REACHED[1])}
    assert len({r.json()["id"] for r in responses if r.status_code == 201}) == 3
    assert active() == len(rows()) == LIMIT


def test_simultaneous_patches_never_store_an_impossible_pair(race, add, rows):
    # fiecare e valida singura; impreuna ar da o eclipsa de Luna inelara
    [target] = add(event_type="ECLIPSE")
    responses = race.run(patch(target, eclipse_type="lunar"), patch(target, eclipse_subtype="annular"))

    [row] = rows()
    pair = (row["eclipse_type"], row["eclipse_subtype"])
    assert pair in {("lunar", None), (None, "annular")}
    first_won = pair[0] is not None
    assert [r.status_code for r in responses] == ([200, 422] if first_won else [422, 200])
    assert_422(responses[1 if first_won else 0], "eclipse_subtype")


def test_simultaneous_patches_of_different_fields_are_both_kept(race, add, rows):
    [target] = add()
    responses = race.run(patch(target, max_distance_km=5), patch(target, hazardous_only=True))
    assert [r.status_code for r in responses] == [200, 200]
    [row] = rows()
    assert (row["max_distance_km"], row["hazardous_only"]) == (5, True)


def test_simultaneous_deletes_succeed_once(race, add, rows):
    [target] = add()
    delete = Request("DELETE", f"{URL}/{target}", None)
    assert sorted(r.status_code for r in race.run(delete, delete)) == [204, 404]
    assert rows() == []


def test_simultaneous_delete_and_patch(race, add, rows):
    [target] = add()
    deleted, patched = race.run(Request("DELETE", f"{URL}/{target}", None), patch(target, max_distance_km=5))
    assert deleted.status_code == 204
    assert patched.status_code in (200, 404)  # dupa cine a fost primul, dar niciodata 500
    assert rows() == []


@pytest.mark.parametrize("operation", ["create", "reactivate"])
def test_a_place_taken_by_another_process_is_counted(ana, engine, add, active, operation):
    # "celalalt proces" e o conexiune sqlite3 directa: un lock din memoria API-ului nu l-ar vedea
    add(count=LIMIT - 1)
    [inactive] = add(is_active=False)
    request = create() if operation == "create" else patch(inactive, is_active=True)
    entered = threading.Event()

    def mark(conn, cursor, statement, parameters, context, executemany):
        if not (statement.lstrip().upper().startswith("SELECT") and "subscriptions" not in statement):
            entered.set()

    other = sqlite3.connect(engine.url.database, isolation_level=None)
    try:
        other.execute("BEGIN IMMEDIATE")
        other.execute("INSERT INTO subscriptions (user_id, event_type, \"trigger\", is_active) "
                      "VALUES (?, 'CME', 'on_appearance', 1)", (ANA,))
        event.listen(engine, "before_cursor_execute", mark)
        with ThreadPoolExecutor(1) as pool:
            pending = pool.submit(ana.request, request.method, request.url, json=request.body)
            assert entered.wait(10)
            time.sleep(0.3)  # timp pentru o implementare care ar numara inainte de blocaj
            assert not pending.done()
            other.execute("COMMIT")
            response = pending.result(timeout=10)
        event.remove(engine, "before_cursor_execute", mark)
    finally:
        other.close()
    assert result(response) == LIMIT_REACHED
    assert active() == LIMIT


# --- baza blocata si erori de scriere

WRITES = {"create": ("POST", URL, NEO, SAVE_FAILED), "update": ("PATCH", f"{URL}/1", {"max_distance_km": 5}, SAVE_FAILED),
          "deactivate": ("PATCH", f"{URL}/1", {"is_active": False}, SAVE_FAILED),
          "reactivate": ("PATCH", f"{URL}/2", {"is_active": True}, SAVE_FAILED),
          "delete": ("DELETE", f"{URL}/1", None, DELETE_FAILED)}


def assert_logged_without_parameters(caplog, reason: str):
    assert any(r.levelno >= logging.ERROR and r.name.startswith("app.") for r in caplog.records)
    assert reason in caplog.text and "[parameters:" not in caplog.text


class TestLockedDatabase:
    @pytest.fixture
    def sqlite_timeout(self):
        return 0.1

    @pytest.mark.parametrize("method, url, body, failure", WRITES.values(), ids=WRITES)
    def test_a_locked_database_is_an_error_and_nothing_is_saved(self, ana, engine, add, rows, caplog,
                                                                method, url, body, failure):
        add()
        add(is_active=False)
        stored = rows()
        other = sqlite3.connect(engine.url.database, isolation_level=None)
        try:
            other.execute("BEGIN IMMEDIATE")
            with caplog.at_level(logging.DEBUG, logger="app"):
                response = ana.request(method, url, json=body)
            assert result(response) == failure
            assert ana.get(URL).status_code == 200  # citirea nu e blocata
        finally:
            other.close()

        assert_logged_without_parameters(caplog, "database is locked")
        assert engine.pool.checkedout() == 0
        assert rows() == stored
        assert ana.request(method, url, json=body).is_success


def test_the_application_waits_five_seconds_for_a_locked_database():
    # baza temporara a aplicatiei (vezi conftest.py), prin engine-ul ei real
    with connection.engine.connect() as conn:
        assert conn.exec_driver_sql("PRAGMA busy_timeout").scalar() == 5000


@pytest.mark.parametrize("name, operation", [("create", "INSERT"), ("update", "UPDATE"), ("deactivate", "UPDATE"),
                                             ("reactivate", "UPDATE"), ("delete", "DELETE")])
def test_a_failed_write_is_rolled_back(ana, engine, add, rows, user_times, caplog, name, operation):
    method, url, body, failure = WRITES[name]
    add()
    add(is_active=False)
    stored, times = rows(), user_times()
    with engine.begin() as conn:
        conn.execute(text(f"CREATE TRIGGER refuse BEFORE {operation} ON subscriptions "
                          "BEGIN SELECT RAISE(ABORT, 'refused'); END"))
    with caplog.at_level(logging.DEBUG, logger="app"):
        response = ana.request(method, url, json=body)

    assert result(response) == failure
    assert_logged_without_parameters(caplog, "refused")
    assert engine.pool.checkedout() == 0
    assert (rows(), user_times()) == (stored, times)

    with engine.begin() as conn:
        conn.execute(text("DROP TRIGGER refuse"))
    assert ana.request(method, url, json=body).is_success


@pytest.mark.parametrize("name", WRITES)
def test_a_failed_commit_is_rolled_back(ana, engine, add, rows, caplog, name):
    method, url, body, failure = WRITES[name]
    add()
    add(is_active=False)
    stored, written = rows(), []

    def note(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith(("INSERT INTO subscriptions", "UPDATE subscriptions", "DELETE FROM subscriptions")):
            written.append(statement)

    def refuse_the_commit(conn):
        if written:
            written.clear()
            raise OperationalError("COMMIT", {}, sqlite3.OperationalError("disk I/O error"))

    event.listen(engine, "before_cursor_execute", note)
    event.listen(engine, "commit", refuse_the_commit)
    try:
        with caplog.at_level(logging.DEBUG, logger="app"):
            response = ana.request(method, url, json=body)
    finally:
        event.remove(engine, "before_cursor_execute", note)
        event.remove(engine, "commit", refuse_the_commit)

    assert result(response) == failure
    assert_logged_without_parameters(caplog, "disk I/O error")
    assert engine.pool.checkedout() == 0
    assert rows() == stored


READS = {"list": (URL, "Could not retrieve the subscriptions"), "read": (f"{URL}/1", "Could not retrieve the subscriptions")}


@pytest.mark.parametrize("url, detail", READS.values(), ids=READS)
def test_a_failed_read_is_hidden(ana, engine, add, caplog, url, detail):
    add()

    def break_the_read(conn, cursor, statement, parameters, context, executemany):
        return (statement + " broken" if "FROM subscriptions" in statement else statement), parameters

    event.listen(engine, "before_cursor_execute", break_the_read, retval=True)
    try:
        with caplog.at_level(logging.DEBUG, logger="app"):
            response = ana.get(url)
    finally:
        event.remove(engine, "before_cursor_execute", break_the_read)
    assert result(response) == (500, {"detail": detail})
    assert_logged_without_parameters(caplog, "broken")
    assert engine.pool.checkedout() == 0
    assert ana.get(url).status_code == 200


@pytest.mark.parametrize("name", ["create", "update"])
def test_a_failed_reread_after_the_write_never_leaks_the_parameters(ana, engine, add, caplog, name):
    # daca randul e recitit dupa scriere si citirea esueaza, eroarea nu are voie sa scape altfel decat ca 500
    method, url, body, failure = WRITES[name]
    add()
    written, broken = [], []

    def break_the_reread(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith(("INSERT INTO subscriptions", "UPDATE subscriptions")):
            written.append(statement)
        elif written and "FROM subscriptions" in statement:
            broken.append(statement)
            statement += " broken"
        return statement, parameters

    event.listen(engine, "before_cursor_execute", break_the_reread, retval=True)
    try:
        with caplog.at_level(logging.DEBUG, logger="app"):
            response = ana.request(method, url, json=body)
    finally:
        event.remove(engine, "before_cursor_execute", break_the_reread)
    assert len(written) == 1
    if broken:
        assert result(response) == failure
    else:
        assert response.is_success
    assert "[parameters:" not in caplog.text
    assert engine.pool.checkedout() == 0


def test_writes_do_not_change_the_dates_of_the_user(ana, add, user_times):
    before = user_times()
    assert before == {"2020-01-01 00:00:00.000000"}
    created = ana.post(URL, json=NEO)
    url = created.headers["Location"]
    statuses = [created.status_code, ana.patch(url, json={"max_distance_km": 5}).status_code,
                ana.patch(url, json={}).status_code, ana.patch(url, json={"min_zhr": 5}).status_code,
                ana.delete(url).status_code, ana.delete(url).status_code]
    add(count=LIMIT)
    statuses.append(ana.post(URL, json=NEO).status_code)
    assert statuses == [201, 200, 200, 422, 204, 404, 409]
    assert user_times() == before
