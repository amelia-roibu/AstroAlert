# jobul NEO pe o baza temporara; NASA e simulat prin monkeypatch pe fetch_neo_feed

from datetime import date

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

from app.database.connection import Base
from app.jobs import __main__ as cli
from app.jobs import neo as neo_job
from app.jobs.registry import JOBS
from app.models import Asteroid, AstronomicalEvent, IngestionRun, NeoApproach
from app.schemas.neo import NeoEvent
from app.services.nasa_errors import NasaUnavailableError
from app.services.persistence import persist_neo_events as real_persist


def make_event(epoch: int) -> NeoEvent:
    return NeoEvent(id="12345", external_id=f"12345:{epoch}", name="Asteroid Alpha",
                    event_date=date(2026, 12, 5), source="NASA NeoWs",
                    close_approach_date=date(2026, 12, 5), is_potentially_hazardous=True,
                    estimated_diameter_km=0.5, miss_distance_km=5_000_000,
                    relative_velocity_km_h=30_000, orbiting_body="Earth")


@pytest.fixture
def session_factory(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'job.db'}")
    Base.metadata.create_all(bind=engine)
    yield sessionmaker(bind=engine, autoflush=False, autocommit=False)
    engine.dispose()


@pytest.fixture
def nasa_events(monkeypatch):
    calls = []

    def fake_fetch(start_date, api_key):
        calls.append((start_date, api_key))
        return [make_event(1), make_event(2)]

    monkeypatch.setattr(neo_job, "fetch_neo_feed", fake_fetch)
    return calls


def counts(session_factory):
    with session_factory() as db:
        return tuple(db.query(model).count()
                     for model in (Asteroid, AstronomicalEvent, NeoApproach))


def runs(session_factory):
    with session_factory() as db:
        return db.query(IngestionRun).order_by(IngestionRun.id).all()


def test_successful_run_records_counts(session_factory, nasa_events):
    run_id = neo_job.run(session_factory, start_date=date(2026, 12, 5), api_key="key")

    (run,) = runs(session_factory)
    assert run.id == run_id
    assert (run.source, run.status) == ("neo", "succeeded")
    assert (run.records_fetched, run.records_inserted, run.records_updated) == (2, 2, 0)
    assert counts(session_factory) == (1, 2, 2)
    assert nasa_events == [(date(2026, 12, 5), "key")]


def test_default_start_date_is_today_utc(session_factory, nasa_events, monkeypatch):
    monkeypatch.setattr(neo_job, "utc_today", lambda: date(2026, 1, 2))

    neo_job.run(session_factory, api_key="key")

    assert nasa_events[0][0] == date(2026, 1, 2)


def test_second_run_changes_nothing(session_factory, nasa_events):
    neo_job.run(session_factory, api_key="key")
    before = counts(session_factory)

    neo_job.run(session_factory, api_key="key")

    first, second = runs(session_factory)
    assert (second.status, second.records_fetched) == ("succeeded", 2)
    assert (second.records_inserted, second.records_updated) == (0, 0)
    assert counts(session_factory) == before


def test_nasa_error_fails_the_run_and_is_reraised(session_factory, monkeypatch):
    def unreachable(start_date, api_key):
        raise NasaUnavailableError("NASA is unreachable")

    monkeypatch.setattr(neo_job, "fetch_neo_feed", unreachable)

    with pytest.raises(NasaUnavailableError):
        neo_job.run(session_factory, api_key="key")

    (run,) = runs(session_factory)
    assert (run.status, run.error_type) == ("failed", "nasa_unavailable")
    assert run.error_message.startswith("NasaUnavailableError")
    assert counts(session_factory) == (0, 0, 0)


def test_database_error_fails_the_run_without_partial_events(session_factory, nasa_events, monkeypatch):
    def persist_with_failing_commit(db, events):
        def failing_commit():
            raise OperationalError("COMMIT", {}, Exception("database is locked"))
        db.commit = failing_commit
        return real_persist(db, events)

    monkeypatch.setattr(neo_job, "persist_neo_events", persist_with_failing_commit)

    with pytest.raises(OperationalError):
        neo_job.run(session_factory, api_key="key")

    (run,) = runs(session_factory)
    assert (run.status, run.error_type) == ("failed", "db_error")
    assert counts(session_factory) == (0, 0, 0)


def test_registry_contains_neo():
    assert JOBS["neo"] is neo_job.run


def test_run_source_is_the_registry_key():
    # o cerere de rulare (requested) se potriveste cu jobul dupa source
    assert neo_job.SOURCE in JOBS


def test_cli_unknown_source_exits_with_error():
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["ingest", "nope"])

    assert exit_info.value.code != 0


def test_cli_success_returns_zero(monkeypatch, capsys):
    monkeypatch.setitem(JOBS, "neo", lambda: 7)

    assert cli.main(["ingest", "neo"]) == 0
    assert "run 7" in capsys.readouterr().out


def test_cli_failure_returns_one(monkeypatch, capsys):
    def failing():
        raise NasaUnavailableError("down")

    monkeypatch.setitem(JOBS, "neo", failing)

    assert cli.main(["ingest", "neo"]) == 1
    assert "NasaUnavailableError" in capsys.readouterr().err
