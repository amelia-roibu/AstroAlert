# worker-ul local: programul, recuperarea la pornire, preluarea cererilor si
# executia pe rand; joburile sunt inlocuite, deci nimic nu contacteaza NASA

import threading
import time
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

import app.services.ingestion_runs as ingestion_runs
import app.services.nasa_jpl as nasa_jpl
import app.services.nasa_donki as nasa_donki
import app.services.nasa_eclipses as nasa_eclipses
import app.worker as worker_module
from app.database.connection import Base
from app.jobs.registry import JOBS
from app.models import IngestionRun
from app.services.ingestion_runs import claim_requested_run, fail_run, finish_run, start_run
from app.services.persistence import SaveResult
from app.worker import SCHEDULES, Worker

NOW = datetime(2026, 12, 22, 13, 45, 10)


@pytest.fixture
def new_session_factory(tmp_path):
    # fiecare apel creeaza un engine separat pe aceeasi baza, ca in procese diferite
    engines = []

    def _new():
        engine = create_engine(f"sqlite:///{(tmp_path / 'worker.db').as_posix()}",
                               connect_args={"check_same_thread": False})
        engines.append(engine)
        return sessionmaker(bind=engine, autoflush=False, autocommit=False)

    Base.metadata.create_all(bind=_new().kw["bind"])
    yield _new
    for engine in engines:
        engine.dispose()


@pytest.fixture
def session_factory(new_session_factory):
    return new_session_factory()


def add_run(session_factory, source, status="requested", at=NOW) -> int:
    with session_factory() as session:
        run = IngestionRun(source=source, status=status, requested_at=at,
                           started_at=None if status == "requested" else at)
        session.add(run)
        session.commit()
        return run.id


def all_runs(session_factory) -> list[IngestionRun]:
    with session_factory() as session:
        return list(session.scalars(select(IngestionRun).order_by(IngestionRun.id)))


def replace_jobs(monkeypatch, failing=(), during=lambda source, run_id: None) -> list[str]:
    # joburi false, cu acelasi contract ca cele reale; returneaza lista importurilor pornite
    calls = []

    def fake_job(source):
        def run(session_factory, run_id=None):
            run_id = start_run(source, session_factory) if run_id is None else run_id
            calls.append(source)
            during(source, run_id)
            if source in failing:
                error = RuntimeError("import failed")
                fail_run(run_id, error, session_factory)
                raise error
            finish_run(run_id, 0, SaveResult(), session_factory)
            return run_id
        return run

    for source in JOBS:
        monkeypatch.setitem(JOBS, source, fake_job(source))
    return calls


# --- programul

def test_every_job_has_a_schedule():
    assert SCHEDULES.keys() == JOBS.keys()


@pytest.mark.parametrize("source, expected", [
    ("neo", ["2026-12-22 18:00", "2026-12-23 00:00", "2026-12-23 06:00", "2026-12-23 12:00"]),
    ("solar-flares", ["2026-12-22 18:15", "2026-12-23 00:15", "2026-12-23 06:15", "2026-12-23 12:15"]),
    ("cmes", ["2026-12-22 18:30", "2026-12-23 00:30", "2026-12-23 06:30", "2026-12-23 12:30"]),
    ("eclipses", ["2027-01-01 05:00", "2027-02-01 05:00"]),
    ("meteor-showers", ["2027-01-01 04:00", "2028-01-01 04:00"]),
])
def test_scheduled_times_are_in_utc(source, expected):
    moment, times = NOW.replace(tzinfo=UTC), []
    for _ in expected:
        fire_time = SCHEDULES[source].trigger.get_next_fire_time(None, moment)
        assert fire_time.utcoffset() == timedelta(0)
        times.append(fire_time.strftime("%Y-%m-%d %H:%M"))
        moment = fire_time + timedelta(seconds=1)

    assert times == expected


# --- recuperarea la pornire

PERIOD_STARTS = {"neo": datetime(2026, 12, 22, 12),
                 "solar-flares": datetime(2026, 12, 22, 12),
                 "cmes": datetime(2026, 12, 22, 12),
                 "eclipses": datetime(2026, 12, 1),
                 "meteor-showers": datetime(2026, 1, 1)}


@pytest.fixture
def fixed_now(monkeypatch):
    # acelasi ceas pentru worker si pentru evidenta rularilor
    monkeypatch.setattr(worker_module, "utc_now", lambda: NOW)
    monkeypatch.setattr(ingestion_runs, "utc_now", lambda: NOW)


def test_recovery_imports_every_source_into_an_empty_database(session_factory, monkeypatch, fixed_now):
    calls = replace_jobs(monkeypatch)

    Worker(session_factory).recover_missed_imports()

    assert sorted(calls) == sorted(JOBS)


@pytest.mark.parametrize("source", PERIOD_STARTS)
def test_recovery_depends_on_the_current_period(source, session_factory, monkeypatch, fixed_now):
    calls = replace_jobs(monkeypatch)
    # celelalte surse sunt la zi
    for other in JOBS.keys() - {source}:
        add_run(session_factory, other, "succeeded")

    add_run(session_factory, source, "succeeded", PERIOD_STARTS[source] - timedelta(seconds=1))
    Worker(session_factory).recover_missed_imports()
    assert calls == [source]

    calls.clear()
    add_run(session_factory, source, "succeeded", PERIOD_STARTS[source])
    Worker(session_factory).recover_missed_imports()
    assert calls == []


def test_recovery_tries_a_failed_source_only_once(session_factory, monkeypatch, fixed_now):
    calls = replace_jobs(monkeypatch, failing={"neo"})
    worker = Worker(session_factory)

    # verificarile urmatoare nu reincearca importul esuat
    for _ in range(3):
        worker.poll()

    # esecul e inregistrat, iar celelalte surse ruleaza
    assert sorted(calls) == sorted(JOBS)
    statuses = {run.source: run.status for run in all_runs(session_factory)}
    assert statuses.pop("neo") == "failed"
    assert set(statuses.values()) == {"succeeded"}


    # la urmatoarea pornire se reincearca doar sursa esuata
    calls.clear()
    Worker(session_factory).poll()
    assert calls == ["neo"]


def test_successful_request_replaces_the_recovery_of_its_source(session_factory, monkeypatch, fixed_now):
    calls = replace_jobs(monkeypatch)
    add_run(session_factory, "neo")

    Worker(session_factory).poll()

    assert calls[0] == "neo"
    assert sorted(calls) == sorted(JOBS)


# --- cererile "requested"

def test_requested_runs_are_processed_oldest_first(session_factory, monkeypatch):
    newer = add_run(session_factory, "neo", at=NOW)
    older = add_run(session_factory, "eclipses", at=NOW - timedelta(hours=1))
    seen = []

    def during(source, run_id):
        # preluarea e deja salvata cand porneste importul
        with session_factory() as session:
            run = session.get(IngestionRun, run_id)
            seen.append((run_id, run.status, run.started_at is not None))

    replace_jobs(monkeypatch, during=during)
    Worker(session_factory).process_requested_runs()

    assert seen == [(older, "running", True), (newer, "running", True)]
    assert [run.status for run in all_runs(session_factory)] == ["succeeded", "succeeded"]


def test_failed_request_does_not_block_the_next_one(session_factory, monkeypatch):
    replace_jobs(monkeypatch, failing={"neo"})
    add_run(session_factory, "neo", at=NOW)
    add_run(session_factory, "cmes", at=NOW + timedelta(minutes=1))

    Worker(session_factory).process_requested_runs()

    assert [run.status for run in all_runs(session_factory)] == ["failed", "succeeded"]


def test_unknown_source_is_marked_as_failed(session_factory, monkeypatch):
    calls = replace_jobs(monkeypatch)
    add_run(session_factory, "mars-weather")

    Worker(session_factory).process_requested_runs()

    run, = all_runs(session_factory)
    assert (run.status, run.error_message) == ("failed", "ValueError: Unknown source: mars-weather")
    assert calls == []


def test_claim_is_lost_if_another_worker_was_faster(new_session_factory):
    # determinist: al doilea worker preia cererea intre SELECT-ul si UPDATE-ul primului
    first, second = new_session_factory(), new_session_factory()
    run_id = add_run(first, "neo")
    claimed_by_second = []

    @event.listens_for(first.kw["bind"], "before_cursor_execute")
    def other_worker_claims(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("UPDATE") and not claimed_by_second:
            claimed_by_second.append(claim_requested_run(second))

    assert claim_requested_run(first) is None
    assert claimed_by_second == [(run_id, "neo")]


def test_two_workers_run_a_request_only_once(new_session_factory, monkeypatch):
    calls = replace_jobs(monkeypatch)
    sources = list(JOBS)
    for source in sources:
        add_run(new_session_factory(), source)
    barrier = threading.Barrier(2)

    def work(worker):
        barrier.wait()
        worker.process_requested_runs()

    threads = [threading.Thread(target=work, args=[Worker(new_session_factory())]) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert sorted(calls) == sorted(sources)
    assert {run.status for run in all_runs(new_session_factory())} == {"succeeded"}


@pytest.mark.parametrize("source", JOBS)
def test_real_jobs_continue_the_claimed_run(source, session_factory, monkeypatch):
    def no_network(*args, **kwargs):
        raise httpx.ConnectError("no network")

    for module in (nasa_jpl, nasa_donki, nasa_eclipses):
        monkeypatch.setattr(module.httpx, "Client", no_network)
    run_id = add_run(session_factory, source)

    Worker(session_factory).process_requested_runs()

    # fara retea esueaza toate in afara de ploile de meteoriti, care au setul de date local
    run, = all_runs(session_factory)
    assert run.id == run_id
    assert run.status == ("succeeded" if source == "meteor-showers" else "failed")


# --- executia pe rand si oprirea

def test_all_imports_run_one_at_a_time(session_factory, monkeypatch):
    active, most_active, lock = 0, 0, threading.Lock()

    def during(source, run_id):
        nonlocal active, most_active
        with lock:
            active += 1
            most_active = max(most_active, active)
        time.sleep(0.05)
        with lock:
            active -= 1

    calls = replace_jobs(monkeypatch, during=during)
    add_run(session_factory, "neo")
    scheduler = Worker(session_factory).create_scheduler()
    # importurile programate devin scadente odata cu recuperarea si cu cererea
    for source in SCHEDULES:
        scheduler.modify_job(source, next_run_time=datetime.now(UTC))
    scheduler.start()
    try:
        # o sarcina care isi asteapta randul nu e sarita, oricat ar astepta
        assert {job.misfire_grace_time for job in scheduler.get_jobs()} == {None}
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            runs = all_runs(session_factory)
            if len(calls) > len(SCHEDULES) and all(run.status == "succeeded" for run in runs):
                break
            time.sleep(0.05)
    finally:
        scheduler.shutdown(wait=True)

    assert set(calls) == set(JOBS)
    assert len(calls) > len(SCHEDULES)
    assert most_active == 1


def test_no_new_import_starts_after_stopping(session_factory, monkeypatch):
    worker = Worker(session_factory)
    # oprirea vine in timpul primului import
    calls = replace_jobs(monkeypatch, during=lambda source, run_id: worker.stopping.set())
    add_run(session_factory, "neo", at=NOW)
    add_run(session_factory, "cmes", at=NOW + timedelta(minutes=1))

    worker.process_requested_runs()
    worker.recover_missed_imports()

    # importul inceput se termina, iar cererea nepreluata ramane pentru urmatoarea pornire
    assert calls == ["neo"]
    assert [run.status for run in all_runs(session_factory)] == ["succeeded", "requested"]


def test_main_stops_cleanly_on_ctrl_c(session_factory, monkeypatch):
    replace_jobs(monkeypatch)
    monkeypatch.setattr(worker_module, "Worker", lambda: Worker(session_factory))

    class InterruptedTime:
        @staticmethod
        def sleep(seconds):
            raise KeyboardInterrupt

    monkeypatch.setattr(worker_module, "time", InterruptedTime)

    assert worker_module.main() == 0
    assert "running" not in {run.status for run in all_runs(session_factory)}
