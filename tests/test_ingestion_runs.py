# rularile de import sunt inregistrate prin sesiuni proprii, pe o baza temporara

from datetime import date

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

from app.database.connection import Base
from app.models import AstronomicalEvent, IngestionRun
from app.models.ingestion import ERROR_MESSAGE_LENGTH
from app.schemas.neo import NeoEvent
from app.services.ingestion_runs import classify_error, fail_run, finish_run, start_run
from app.services.meteor_dataset import DatasetError
from app.services.nasa_errors import (NasaConfigurationError, NasaDataError, NasaError,
                                      NasaResponseError, NasaUnavailableError,)
from app.services.persistence import SaveResult, persist_neo_events


@pytest.fixture
def session_factory(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'runs.db'}")
    Base.metadata.create_all(bind=engine)
    yield sessionmaker(bind=engine, autoflush=False, autocommit=False)
    engine.dispose()


def load_run(session_factory, run_id) -> IngestionRun:
    with session_factory() as session:
        return session.get(IngestionRun, run_id)


def test_start_run_records_a_running_run(session_factory):
    run_id = start_run("NASA NeoWs", session_factory)

    run = load_run(session_factory, run_id)
    assert run.source == "NASA NeoWs"
    assert run.status == "running"
    assert run.requested_at == run.started_at
    assert run.finished_at is None
    assert run.records_fetched is None
    assert run.error_type is None
    assert run.requested_at.tzinfo is None


def test_finish_run_stores_the_counts(session_factory):
    run_id = start_run("NASA NeoWs", session_factory)

    finish_run(run_id, 10, SaveResult(inserted=4, updated=2, new_event_ids=(1, 2, 3, 4)), session_factory)

    run = load_run(session_factory, run_id)
    assert run.status == "succeeded"
    assert (run.records_fetched, run.records_inserted, run.records_updated) == (10, 4, 2)
    assert run.finished_at >= run.started_at
    assert run.error_type is None


@pytest.mark.parametrize("error, expected", [
    (NasaUnavailableError("timeout"), "nasa_unavailable"),
    (NasaResponseError("server error", 503), "nasa_unavailable"),
    (NasaResponseError("too many requests", 429), "nasa_rate_limited"),
    (NasaConfigurationError("missing key"), "configuration_error"),
    (NasaResponseError("forbidden", 403), "configuration_error"),
    (NasaResponseError("unauthorized", 401), "configuration_error"),
    (NasaDataError("bad json"), "parse_error"),
    (DatasetError("bad dataset"), "parse_error"),
    (OperationalError("INSERT", {}, Exception("locked")), "db_error"),
    (RuntimeError("boom"), "unexpected_error"),
    (NasaResponseError("not found", 404), "unexpected_error"),
    (NasaError("generic"), "unexpected_error"),
])
def test_classify_error(error, expected):
    assert classify_error(error) == expected


def test_fail_run_records_type_and_message(session_factory):
    run_id = start_run("NASA NeoWs", session_factory)

    fail_run(run_id, NasaResponseError("NASA answered 429", 429), session_factory)

    run = load_run(session_factory, run_id)
    assert run.status == "failed"
    assert run.error_type == "nasa_rate_limited"
    assert run.error_message == "NasaResponseError: NASA answered 429"
    assert run.finished_at is not None
    assert run.records_inserted is None


def test_fail_run_truncates_long_messages(session_factory):
    run_id = start_run("NASA NeoWs", session_factory)

    fail_run(run_id, RuntimeError("x" * 2000), session_factory)

    message = load_run(session_factory, run_id).error_message
    assert len(message) == ERROR_MESSAGE_LENGTH
    assert message.startswith("RuntimeError: xxx")


def test_unknown_run_is_reported(session_factory):
    with pytest.raises(LookupError):
        fail_run(999, RuntimeError("boom"), session_factory)


def test_failed_run_stays_recorded_when_the_import_is_rolled_back(session_factory):
    # importul scrie, apoi esueaza la commit: evenimentele dispar, rularea ramane "failed"
    event = NeoEvent(id="1", external_id="1:1", name="Alpha", event_date=date(2026, 12, 5),
                     source="NASA NeoWs", close_approach_date=date(2026, 12, 5),
                     is_potentially_hazardous=False, estimated_diameter_km=0.1,
                     miss_distance_km=1.0, relative_velocity_km_h=1.0, orbiting_body="Earth")
    run_id = start_run("NASA NeoWs", session_factory)
    import_session = session_factory()

    def failing_commit():
        raise OperationalError("COMMIT", {}, Exception("database is locked"))

    import_session.commit = failing_commit
    try:
        persist_neo_events(import_session, [event])
    except OperationalError as error:
        fail_run(run_id, error, session_factory)
    finally:
        import_session.close()

    with session_factory() as session:
        assert session.query(AstronomicalEvent).count() == 0
    run = load_run(session_factory, run_id)
    assert (run.status, run.error_type) == ("failed", "db_error")
