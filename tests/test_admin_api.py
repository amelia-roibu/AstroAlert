# endpoint-urile de admin pentru importuri, in aplicatia reala: token-uri semnate,
# baza SQLite temporara, joburi simulate; nimic nu contacteaza NASA

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.orm import sessionmaker

from app.auth.dependencies import get_token_validator
from app.core.sources import IngestionSource
from app.database.connection import Base, get_db
from app.jobs.registry import JOBS
from app.main import app
from app.models import IngestionRun, User
from app.models.ingestion import RunStatus
from app.services.ingestion_runs import fail_run, finish_run
from app.services.persistence import SaveResult
from app.worker import Worker
from auth_helpers import MISSING, OID, FakeJwks, jwk, make_token
from test_env_file import PROJECT_ROOT, run_python

NOW = datetime(2026, 12, 24, 10, 0, 0)
RUNS = "/api/admin/ingestion/runs"
SOURCES = ["neo", "eclipses", "meteor-showers", "solar-flares", "cmes"]
SUMMARY_KEYS = {"id", "source", "status", "requested_at", "started_at", "finished_at",
                "records_fetched", "records_inserted", "records_updated", "error_type"}
MAX_ID = 2147483647

ROUTES = [("POST", "/api/admin/ingestion/neo/run"), ("GET", f"{RUNS}?source=neo"), ("GET", f"{RUNS}/1")]
INVALID_ROUTES = [("POST", "/api/admin/ingestion/mars/run"), ("GET", f"{RUNS}?limit=0"), ("GET", f"{RUNS}/0")]
ROUTE_IDS = ["create", "list", "details"]


def run_url(source: str) -> str:
    return f"/api/admin/ingestion/{source}/run"


def bearer(**claims) -> dict:
    return {"Authorization": f"Bearer {make_token(**claims)}"}


@pytest.fixture
def engine(tmp_path):
    test_engine = create_engine(f"sqlite:///{(tmp_path / 'admin.db').as_posix()}")
    Base.metadata.create_all(bind=test_engine)
    yield test_engine
    test_engine.dispose()


@pytest.fixture
def session_factory(engine):
    return sessionmaker(bind=engine, autoflush=False, autocommit=False)


@pytest.fixture
def client(session_factory, monkeypatch):
    def override_get_db():
        with session_factory() as db:
            yield db

    validator = FakeJwks(jwk("main")).validator()
    monkeypatch.setitem(app.dependency_overrides, get_db, override_get_db)
    monkeypatch.setitem(app.dependency_overrides, get_token_validator, lambda: validator)
    return TestClient(app)


@pytest.fixture
def admin(client):
    client.headers.update(bearer(roles=["Admin"]))
    return client


@pytest.fixture
def add_run(session_factory):
    def add(source="neo", status="requested", at=NOW, **values) -> int:
        with session_factory() as session:
            run = IngestionRun(source=source, status=status, requested_at=at, **values)
            session.add(run)
            session.commit()
            return run.id
    return add


def stored_runs(session_factory) -> list[tuple]:
    with session_factory() as session:
        return [tuple(row) for row in session.execute(
            select(IngestionRun.id, IngestionRun.source, IngestionRun.status).order_by(IngestionRun.id))]


# --- autorizare

REFUSED = {"anonymous": ({}, 401),
           "junk token": ({"Authorization": "Bearer junk"}, 401),
           "user": ({"roles": ["User"]}, 403),
           "no roles": ({"roles": MISSING}, 403)}


@pytest.mark.parametrize("credentials, status", REFUSED.values(), ids=REFUSED.keys())
@pytest.mark.parametrize("routes", [ROUTES, INVALID_ROUTES], ids=["valid", "invalid"])
@pytest.mark.parametrize("route", range(3), ids=ROUTE_IDS)
def test_refused_before_validation_and_without_a_new_run(client, session_factory, route, routes,
                                                         credentials, status):
    headers = bearer(**credentials) if "roles" in credentials else credentials
    response = client.request(*routes[route], headers=headers)

    assert response.status_code == status
    assert ("WWW-Authenticate" in response.headers) == (status == 401)
    assert stored_runs(session_factory) == []


@pytest.mark.parametrize("route, valid_status", [(0, 202), (1, 200), (2, 200)], ids=ROUTE_IDS)
def test_admin_is_accepted_and_only_then_parameters_are_validated(admin, add_run, route, valid_status):
    add_run()
    assert admin.request(*ROUTES[route]).status_code == valid_status
    assert admin.request(*INVALID_ROUTES[route]).status_code == 422


# --- crearea unei cereri

@pytest.mark.parametrize("source", SOURCES)
def test_create_a_requested_run(admin, session_factory, source):
    before = datetime.now(UTC).replace(tzinfo=None)
    response = admin.post(run_url(source))
    after = datetime.now(UTC).replace(tzinfo=None)

    body = response.json()
    assert response.status_code == 202
    assert before <= datetime.fromisoformat(body["requested_at"]) <= after
    assert body == {**dict.fromkeys(SUMMARY_KEYS), "id": 1, "source": source, "status": "requested",
                    "requested_at": body["requested_at"]}
    assert stored_runs(session_factory) == [(1, source, "requested")]

    assert response.headers["Location"] == f"{RUNS}/1"
    details = admin.get(response.headers["Location"])
    assert (details.status_code, details.json()) == (200, {**body, "error_message": None})


@pytest.mark.parametrize("source", ["mars", "NEO", "meteor_showers", "%20neo"])
def test_unknown_source_is_rejected(admin, session_factory, source):
    assert admin.post(run_url(source)).status_code == 422
    assert stored_runs(session_factory) == []


def test_a_pending_request_is_reused(admin, session_factory):
    first, second = admin.post(run_url("neo")), admin.post(run_url("neo"))

    assert (second.status_code, second.json()) == (202, first.json())
    assert second.headers["Location"] == first.headers["Location"]
    assert stored_runs(session_factory) == [(1, "neo", "requested")]


@pytest.mark.parametrize("status", ["running", "succeeded", "failed"])
def test_a_run_that_is_not_pending_is_not_reused(admin, add_run, session_factory, status):
    old = add_run(status=status)
    new = admin.post(run_url("neo")).json()

    assert new["status"] == "requested"
    assert stored_runs(session_factory) == [(old, "neo", status), (new["id"], "neo", "requested")]


def test_sources_are_independent(admin, session_factory):
    ids = [admin.post(run_url(source)).json()["id"] for source in SOURCES]
    assert [admin.post(run_url(source)).json()["id"] for source in SOURCES] == ids
    assert stored_runs(session_factory) == [(i, source, "requested") for i, source in zip(ids, SOURCES)]


def test_the_oldest_pending_request_is_reused(admin, add_run):
    add_run(at=NOW)
    oldest = add_run(at=NOW - timedelta(hours=1))
    add_run(at=NOW - timedelta(hours=1))
    add_run(at=NOW - timedelta(hours=2), status="running")
    assert admin.post(run_url("neo")).json()["id"] == oldest


def test_simultaneous_requests_never_fail(admin, engine, session_factory):
    # toate cererile citesc tabela inainte ca vreuna sa scrie, deci cursa are loc sigur
    count = 5
    admin.get(RUNS)  # utilizatorul exista deja, cursa este doar pentru rulari
    barrier, seen_threads = threading.Barrier(count), set()

    def wait_for_the_others(conn, cursor, statement, parameters, context, executemany):
        if "FROM ingestion_runs" in statement and threading.get_ident() not in seen_threads:
            seen_threads.add(threading.get_ident())
            try:
                barrier.wait(timeout=5)
            except threading.BrokenBarrierError:
                pass

    event.listen(engine, "after_cursor_execute", wait_for_the_others)
    headers = bearer(roles=["Admin"])
    with ThreadPoolExecutor(count) as pool:
        responses = list(pool.map(lambda _: TestClient(app).post(run_url("neo"), headers=headers), range(count)))
    event.remove(engine, "after_cursor_execute", wait_for_the_others)

    assert len(seen_threads) == count and not barrier.broken
    assert [r.status_code for r in responses] == [202] * count
    # doua cereri simultane pot crea doua rulari, dar fiecare ID returnat exista
    assert {(r.json()["id"], "neo", "requested") for r in responses} <= set(stored_runs(session_factory))


def test_log_identifies_the_run_but_not_the_person(admin, add_run, session_factory, caplog):
    with session_factory() as session:
        session.add(User(id=8123, entra_object_id=OID, email="ana@example.com"))
        session.commit()
    add_run(id=4710, status="succeeded")
    token = make_token(roles=["Admin"])

    with caplog.at_level(logging.DEBUG, logger="app"):
        response = admin.post(run_url("solar-flares"), headers={"Authorization": f"Bearer {token}"})

    assert response.json()["id"] == 4711
    messages = [r.getMessage() for r in caplog.records
                if (r.name, r.levelname) == ("app.routers.admin", "INFO")]
    assert len(messages) == 1
    assert all(value in messages[0] for value in ("4711", "solar-flares", "8123"))
    assert OID not in caplog.text and "ana@example.com" not in caplog.text
    assert not any(segment in caplog.text for segment in token.split("."))


# --- lista

def test_empty_list_uses_the_default_paging(admin):
    response = admin.get(RUNS)
    assert (response.status_code, response.json()) == (200, {"total_runs": 0, "limit": 50, "offset": 0, "runs": []})


def test_list_shows_the_summary_without_the_error_message(admin, add_run):
    add_run("cmes", "failed", started_at=NOW, finished_at=NOW + timedelta(seconds=5), records_fetched=3,
            records_inserted=2, records_updated=1, error_type="db_error", error_message="secret details")
    response = admin.get(RUNS)

    assert response.json()["runs"] == [{
        "id": 1, "source": "cmes", "status": "failed", "requested_at": "2026-12-24T10:00:00",
        "started_at": "2026-12-24T10:00:00", "finished_at": "2026-12-24T10:00:05", "records_fetched": 3,
        "records_inserted": 2, "records_updated": 1, "error_type": "db_error"}]
    assert "error_message" not in response.text and "secret details" not in response.text


@pytest.mark.parametrize("query, expected", [
    ("", [6, 5, 4, 3, 2, 1]),
    ("source=neo", [4, 2, 1]),
    ("status=failed", [5, 4, 2]),
    ("source=neo&status=failed", [4, 2]),
    ("source=neo&status=failed&limit=1", [4]),
    ("source=neo&status=failed&limit=1&offset=1", [2]),
    ("source=neo&offset=3", []),
    ("source=eclipses", []),
    ("source=cmes&status=running", []),
])
def test_filters_and_total(admin, add_run, query, expected):
    for i, (source, status) in enumerate([("neo", "succeeded"), ("neo", "failed"), ("cmes", "requested"),
                                          ("neo", "failed"), ("cmes", "failed"), ("solar-flares", "running")]):
        add_run(source, status, at=NOW + timedelta(minutes=i))
    body = admin.get(f"{RUNS}?{query}").json()

    assert [run["id"] for run in body["runs"]] == expected
    # totalul tine cont de filtre, dar nu si de paginare
    filters = "&".join(part for part in query.split("&") if part.startswith(("source", "status")))
    totals = {"": 6, "source=neo": 3, "status=failed": 3, "source=neo&status=failed": 2,
              "source=eclipses": 0, "source=cmes&status=running": 0}
    assert body["total_runs"] == totals[filters]


def test_newest_first_with_the_id_as_tie_breaker(admin, add_run):
    # ordinea ID-urilor difera de ordinea momentelor
    for minutes in (5, 0, 9, 5, 5):
        add_run(at=NOW + timedelta(minutes=minutes))
    assert [run["id"] for run in admin.get(RUNS).json()["runs"]] == [3, 5, 4, 1, 2]


def test_pages_have_no_overlaps_or_gaps(admin, add_run):
    for _ in range(7):
        add_run()
    pages = [admin.get(RUNS, params={"limit": 3, "offset": offset}).json() for offset in (0, 3, 6, 9)]

    assert [[run["id"] for run in page["runs"]] for page in pages] == [[7, 6, 5], [4, 3, 2], [1], []]
    assert {(page["total_runs"], page["limit"]) for page in pages} == {(7, 3)}
    assert [page["offset"] for page in pages] == [0, 3, 6, 9]


@pytest.mark.parametrize("query, status", [
    ("limit=1", 200), ("limit=200", 200), ("limit=0", 422), ("limit=201", 422), ("limit=-1", 422),
    (f"limit={'9' * 30}", 422), ("limit=x", 422),
    ("offset=0", 200), (f"offset={MAX_ID}", 200), ("offset=-1", 422), (f"offset={MAX_ID + 1}", 422),
    (f"offset={'9' * 30}", 422), ("source=mars", 422), ("status=done", 422), ("source=", 422), ("status=", 422),
])
def test_list_parameter_limits(admin, query, status):
    assert admin.get(f"{RUNS}?{query}").status_code == status


def test_a_stored_unknown_source_does_not_break_reading(admin, add_run):
    # de exemplu, o sursa eliminata intre timp din aplicatie
    add_run("retired-source", "failed")
    assert admin.get(RUNS).json()["runs"][0]["source"] == "retired-source"
    assert admin.get(f"{RUNS}/1").json()["source"] == "retired-source"


# --- detalii

def test_details_include_the_error_message(admin, add_run):
    add_run()
    run_id = add_run("neo", "failed", started_at=NOW + timedelta(seconds=1), finished_at=NOW + timedelta(seconds=2),
                     records_fetched=30, records_inserted=20, records_updated=10,
                     error_type="nasa_unavailable", error_message="NasaUnavailableError: timeout")
    response = admin.get(f"{RUNS}/{run_id}")

    assert (response.status_code, response.json()) == (200, {
        "id": run_id, "source": "neo", "status": "failed", "requested_at": "2026-12-24T10:00:00",
        "started_at": "2026-12-24T10:00:01", "finished_at": "2026-12-24T10:00:02", "records_fetched": 30,
        "records_inserted": 20, "records_updated": 10, "error_type": "nasa_unavailable",
        "error_message": "NasaUnavailableError: timeout"})


@pytest.mark.parametrize("run_id", [2, MAX_ID])
def test_missing_run(admin, add_run, run_id):
    add_run()
    response = admin.get(f"{RUNS}/{run_id}")
    assert (response.status_code, response.json()) == (404, {"detail": "Ingestion run not found"})


@pytest.mark.parametrize("run_id", [0, -1, MAX_ID + 1, "9" * 30, "abc"])
def test_invalid_run_id(admin, run_id):
    assert admin.get(f"{RUNS}/{run_id}").status_code == 422


# --- fluxul complet cu worker-ul

@pytest.mark.parametrize("error, expected", [
    (None, {"status": "succeeded", "records_fetched": 7, "records_inserted": 4, "records_updated": 2,
            "error_type": None, "error_message": None}),
    (RuntimeError("import failed"),
     {"status": "failed", "records_fetched": None, "records_inserted": None, "records_updated": None,
      "error_type": "unexpected_error", "error_message": "RuntimeError: import failed"}),
], ids=["success", "failure"])
def test_worker_executes_the_request_and_the_api_shows_the_result(admin, session_factory, monkeypatch,
                                                                  error, expected):
    during = []

    def fake_job(session_factory, run_id=None):
        during.append(admin.get(f"{RUNS}/{run_id}").json())
        if error:
            fail_run(run_id, error, session_factory)
            raise error
        finish_run(run_id, 7, SaveResult(inserted=4, updated=2), session_factory)
        return run_id

    def other_job(session_factory, run_id=None):
        raise AssertionError("only the requested source must run")

    for source in JOBS:
        monkeypatch.setitem(JOBS, source, fake_job if source == "cmes" else other_job)

    location = admin.post(run_url("cmes")).headers["Location"]
    assert during == []
    assert admin.get(location).json()["status"] == "requested"

    Worker(session_factory).process_requested_runs()

    assert [(run["status"], run["finished_at"]) for run in during] == [("running", None)]
    details = admin.get(location).json()
    assert {name: details[name] for name in expected} == expected
    assert details["requested_at"] <= details["started_at"] <= details["finished_at"]
    listed = admin.get(RUNS).json()["runs"]
    assert listed == [{name: details[name] for name in SUMMARY_KEYS}]


# --- erori ale bazei de date

DATABASE_ERRORS = ["Could not request the import", *["Could not retrieve the ingestion runs"] * 2]


@pytest.mark.parametrize("route, detail", list(enumerate(DATABASE_ERRORS)), ids=ROUTE_IDS)
def test_database_error_is_hidden_and_the_connection_released(admin, engine, caplog, route, detail):
    admin.get(RUNS)
    # tabela users ramane, deci esueaza interogarea rutei, nu incarcarea utilizatorului
    IngestionRun.__table__.drop(engine)
    with caplog.at_level(logging.DEBUG, logger="app"):
        response = admin.request(*ROUTES[route])

    assert (response.status_code, response.json()) == (500, {"detail": detail})
    assert any(r.name == "app.routers.admin" and r.levelno >= logging.ERROR for r in caplog.records)
    assert "[parameters:" not in caplog.text
    assert engine.pool.checkedout() == 0

    IngestionRun.__table__.create(engine)
    assert admin.post(run_url("neo")).status_code == 202


def test_failed_insert_is_rolled_back(admin, engine, session_factory, caplog):
    with engine.begin() as connection:
        connection.execute(text("CREATE TRIGGER refuse BEFORE INSERT ON ingestion_runs "
                                "BEGIN SELECT RAISE(ABORT, 'refused'); END"))
    with caplog.at_level(logging.DEBUG, logger="app"):
        response = admin.post(run_url("neo"))

    assert (response.status_code, response.json()) == (500, {"detail": "Could not request the import"})
    assert "refused" in caplog.text and "[parameters:" not in caplog.text
    assert stored_runs(session_factory) == []

    with engine.begin() as connection:
        connection.execute(text("DROP TRIGGER refuse"))
    assert admin.post(run_url("neo")).status_code == 202


def test_failed_reread_keeps_the_saved_request(admin, engine, session_factory, caplog):
    # INSERT si commit reusesc, dar SELECT-ul care reciteste rularea esueaza
    inserted = []

    def break_the_reread(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("INSERT INTO ingestion_runs"):
            inserted.append(statement)
        elif inserted and "FROM ingestion_runs" in statement:
            statement += " broken"
        return statement, parameters

    event.listen(engine, "before_cursor_execute", break_the_reread, retval=True)
    with caplog.at_level(logging.DEBUG, logger="app"):
        response = admin.post(run_url("neo"))
    event.remove(engine, "before_cursor_execute", break_the_reread)

    assert len(inserted) == 1
    assert (response.status_code, response.json()) == (500, {"detail": "Could not request the import"})
    assert "broken" in caplog.text and "[parameters:" not in caplog.text
    assert stored_runs(session_factory) == [(1, "neo", "requested")]

    retry = admin.post(run_url("neo"))
    assert (retry.status_code, retry.json()["id"]) == (202, 1)
    assert stored_runs(session_factory) == [(1, "neo", "requested")]


# --- contractul si izolarea

def test_sources_and_statuses_match_the_jobs_and_the_model():
    assert {source.value for source in IngestionSource} == JOBS.keys()
    assert {status.value for status in RunStatus} == {"requested", "running", "succeeded", "failed"}


def test_openapi_documents_the_enums_and_the_accepted_status():
    schema = app.openapi()
    paths, components = schema["paths"], schema["components"]["schemas"]
    create = paths["/api/admin/ingestion/{source}/run"]["post"]

    assert "202" in create["responses"] and "200" not in create["responses"]
    assert components["IngestionSource"]["enum"] == SOURCES
    assert components["RunStatus"]["enum"] == ["requested", "running", "succeeded", "failed"]
    assert "IngestionSource" in str(create["parameters"])
    list_parameters = str(paths[RUNS]["get"]["parameters"])
    assert "IngestionSource" in list_parameters and "RunStatus" in list_parameters


USE_THE_ROUTES = """
import sys
from fastapi.testclient import TestClient
from app.auth.dependencies import CurrentUser, get_current_user
from app.database.connection import Base, engine
from app.main import app

Base.metadata.create_all(engine)
app.dependency_overrides[get_current_user] = lambda: CurrentUser(1, "oid", None, frozenset({"Admin"}))
client = TestClient(app)
created = client.post("/api/admin/ingestion/neo/run")
runs = client.get("/api/admin/ingestion/runs").json()["runs"]
details = client.get(created.headers["Location"]).json()
print(created.status_code, len(runs), details["status"])
print([name for name in sys.modules if name.startswith(
    ("app.jobs", "app.worker", "app.services.nasa.", "app.services.nasa_donki", "app.services.nasa_eclipses"))
    or name == "app.services.nasa"])
"""


def test_the_api_process_does_not_load_the_jobs_the_worker_or_the_nasa_clients(tmp_path):
    output = run_python(PROJECT_ROOT, "-c", USE_THE_ROUTES, APP_ENV="",
                        DATABASE_URL=f"sqlite:///{(tmp_path / 'isolated.db').as_posix()}")
    assert output.splitlines() == ["202 1 requested", "[]"]
