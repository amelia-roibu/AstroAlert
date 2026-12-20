# jobul de import al ploilor de meteoriti pe o baza temporara, fara retea

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

from app.database.connection import Base
from app.jobs import __main__ as cli
from app.jobs import meteor_showers as job
from app.jobs.registry import JOBS
from app.models import AstronomicalEvent, IngestionRun, MeteorShowerDetail
from app.services.meteor_dataset import DatasetError


@pytest.fixture
def engine(tmp_path):
    test_engine = create_engine(f"sqlite:///{tmp_path / 'job.db'}")
    Base.metadata.create_all(bind=test_engine)
    yield test_engine
    test_engine.dispose()


@pytest.fixture
def session_factory(engine):
    return sessionmaker(bind=engine, autoflush=False, autocommit=False)


def runs(session_factory):
    with session_factory() as db:
        return db.query(IngestionRun).order_by(IngestionRun.id).all()


def counts(session_factory):
    with session_factory() as db:
        return (db.query(AstronomicalEvent).count(), db.query(MeteorShowerDetail).count())


def test_full_run(session_factory):
    run_id = job.run(session_factory)

    (run,) = runs(session_factory)
    assert run.id == run_id
    assert (run.source, run.status) == ("meteor-showers", "succeeded")
    assert (run.records_fetched, run.records_inserted, run.records_updated) == (360, 360, 0)
    assert counts(session_factory) == (360, 360)


def test_second_run_changes_nothing(session_factory):
    job.run(session_factory)

    job.run(session_factory)

    _, second = runs(session_factory)
    assert (second.status, second.records_fetched) == ("succeeded", 360)
    assert (second.records_inserted, second.records_updated) == (0, 0)
    assert counts(session_factory) == (360, 360)


def test_custom_year_range(session_factory):
    job.run(session_factory, first_year=2026, last_year=2027)

    (run,) = runs(session_factory)
    assert (run.records_fetched, run.records_inserted) == (18, 18)
    assert counts(session_factory) == (18, 18)


@pytest.mark.parametrize("first, last", [(2010, 2020), (2020, 2051), (2030, 2029)])
def test_invalid_range_fails_and_saves_nothing(session_factory, first, last):
    with pytest.raises(ValueError):
        job.run(session_factory, first_year=first, last_year=last)

    (run,) = runs(session_factory)
    assert (run.status, run.error_type) == ("failed", "unexpected_error")
    assert run.error_message.startswith("ValueError")
    assert counts(session_factory) == (0, 0)


def test_broken_dataset_is_parse_error(session_factory, monkeypatch):
    def broken():
        raise DatasetError("broken")

    monkeypatch.setattr(job, "load_meteor_dataset", broken)

    with pytest.raises(DatasetError):
        job.run(session_factory)

    (run,) = runs(session_factory)
    assert (run.status, run.error_type) == ("failed", "parse_error")
    assert counts(session_factory) == (0, 0)


def test_db_error_during_persist_leaves_no_partial_events(session_factory, monkeypatch):
    real = job.persist_meteor_shower_events

    def failing(db, events):
        # esueaza dupa ce a scris o parte din date, in aceeasi tranzactie
        real_flush = db.flush
        state = {"calls": 0}

        def flush(*args, **kwargs):
            state["calls"] += 1
            if state["calls"] > 5:
                raise OperationalError("INSERT", {}, Exception("disk error"))
            return real_flush(*args, **kwargs)

        db.flush = flush
        return real(db, events)

    monkeypatch.setattr(job, "persist_meteor_shower_events", failing)

    with pytest.raises(OperationalError):
        job.run(session_factory)

    (run,) = runs(session_factory)
    assert (run.status, run.error_type) == ("failed", "db_error")
    assert counts(session_factory) == (0, 0)


def test_only_event_tables_and_run_log_are_written(session_factory, engine):
    job.run(session_factory)

    with engine.connect() as conn:
        for table in inspect(engine).get_table_names():
            count = conn.execute(text(f'SELECT COUNT(*) FROM "{table}"')).scalar()
            if table in ("astronomical_events", "meteor_shower_details"):
                assert count == 360
            elif table == "ingestion_runs":
                assert count == 1
            else:
                assert count == 0, table


def test_registry_and_cli(session_factory, monkeypatch):
    assert JOBS["meteor-showers"] is job.run
    monkeypatch.setitem(JOBS, "meteor-showers", lambda: job.run(session_factory))

    assert cli.main(["ingest", "meteor-showers"]) == 0
    assert runs(session_factory)[0].status == "succeeded"
