# jobul solar-flares pe o baza temporara; DONKI e simulat prin httpx.MockTransport

import json
from datetime import date
from pathlib import Path

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

import app.services.nasa_donki as donki
from app.database.connection import Base
from app.jobs import __main__ as cli
from app.jobs import solar_flares as job
from app.jobs.registry import JOBS
from app.models import AstronomicalEvent, IngestionRun, SolarFlareDetail
from app.services.nasa_errors import NasaConfigurationError, NasaDataError, NasaUnavailableError
from app.services.persistence import persist_solar_flare_events as real_persist

REAL_CLIENT = httpx.Client
SAMPLE = json.loads((Path(__file__).parent / "fixtures" / "donki" / "flr_sample.json").read_text())
TODAY = date(2026, 12, 22)


@pytest.fixture
def session_factory(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'job.db'}")
    Base.metadata.create_all(bind=engine)
    yield sessionmaker(bind=engine, autoflush=False, autocommit=False)
    engine.dispose()


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    monkeypatch.setattr(job, "utc_today", lambda: TODAY)


@pytest.fixture
def donki_requests(monkeypatch):
    # cererile primite de "server"; raspunsul se schimba prin lista body
    state = {"requests": [], "handler": lambda request: httpx.Response(200, json=SAMPLE)}

    def handler(request):
        state["requests"].append(request)
        return state["handler"](request)

    def client_factory(**kwargs):
        return REAL_CLIENT(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(donki.httpx, "Client", client_factory)
    return state


def answer(state, **response_kwargs):
    state["handler"] = lambda request: httpx.Response(**response_kwargs)


def counts(session_factory):
    with session_factory() as db:
        return tuple(db.query(model).count() for model in (AstronomicalEvent, SolarFlareDetail))


def runs(session_factory):
    with session_factory() as db:
        return db.query(IngestionRun).order_by(IngestionRun.id).all()


def test_successful_run_records_counts(session_factory, donki_requests):
    run_id = job.run(session_factory)

    (run,) = runs(session_factory)
    assert run.id == run_id
    assert (run.source, run.status) == ("solar-flares", "succeeded")
    assert (run.records_fetched, run.records_inserted, run.records_updated) == (7, 7, 0)
    assert counts(session_factory) == (7, 7)


def test_second_run_changes_nothing(session_factory, donki_requests):
    job.run(session_factory)

    job.run(session_factory)

    first, second = runs(session_factory)
    assert (second.status, second.records_fetched) == ("succeeded", 7)
    assert (second.records_inserted, second.records_updated) == (0, 0)
    assert counts(session_factory) == (7, 7)


def test_empty_response_succeeds_with_zero(session_factory, donki_requests):
    answer(donki_requests, status_code=200, json=[])

    job.run(session_factory)

    (run,) = runs(session_factory)
    assert run.status == "succeeded"
    assert (run.records_fetched, run.records_inserted, run.records_updated) == (0, 0, 0)
    assert counts(session_factory) == (0, 0)


@pytest.mark.parametrize("response, error, error_type", [
    (dict(status_code=200, text="not json"), NasaDataError, "parse_error"),
    (dict(status_code=429, text="slow down"), Exception, "nasa_rate_limited"),
    (dict(status_code=503, text="down"), Exception, "nasa_unavailable"),
    (dict(status_code=500, text="boom"), Exception, "nasa_unavailable"),
    (dict(status_code=401, text="no"), Exception, "configuration_error"),
    (dict(status_code=403, text="no"), Exception, "configuration_error"),
])
def test_errors_fail_the_run_and_are_reraised(session_factory, donki_requests,
                                              response, error, error_type):
    answer(donki_requests, **response)

    with pytest.raises(error):
        job.run(session_factory)

    (run,) = runs(session_factory)
    assert (run.status, run.error_type) == ("failed", error_type)
    assert run.error_message
    assert counts(session_factory) == (0, 0)


def test_network_error_is_nasa_unavailable(session_factory, donki_requests):
    def refuse(request):
        raise httpx.ConnectError("refused", request=request)

    donki_requests["handler"] = refuse

    with pytest.raises(NasaUnavailableError):
        job.run(session_factory)

    (run,) = runs(session_factory)
    assert (run.status, run.error_type) == ("failed", "nasa_unavailable")


def test_database_error_fails_the_run_without_partial_rows(session_factory, donki_requests,
                                                           monkeypatch):
    def persist_with_failing_commit(db, events):
        def failing_commit():
            raise OperationalError("COMMIT", {}, Exception("database is locked"))
        db.commit = failing_commit
        return real_persist(db, events)

    monkeypatch.setattr(job, "persist_solar_flare_events", persist_with_failing_commit)

    with pytest.raises(OperationalError):
        job.run(session_factory)

    (run,) = runs(session_factory)
    assert (run.status, run.error_type) == ("failed", "db_error")
    assert counts(session_factory) == (0, 0)


@pytest.mark.parametrize("days, start", [(1, "2026-12-22"), (30, "2026-11-23"), (60, "2026-10-24")])
def test_window_is_today_minus_days_minus_one(session_factory, donki_requests, days, start):
    job.run(session_factory, days=days)

    (request,) = donki_requests["requests"]
    assert dict(request.url.params) == {"startDate": start, "endDate": "2026-12-22",
                                        "catalog": "M2M_CATALOG", "version": "Latest"}


@pytest.mark.parametrize("days", [0, 61, -1])
def test_days_out_of_range_fail_before_any_request(session_factory, donki_requests, days):
    with pytest.raises(NasaConfigurationError):
        job.run(session_factory, days=days)

    assert donki_requests["requests"] == []
    (run,) = runs(session_factory)
    assert (run.status, run.error_type) == ("failed", "configuration_error")
    assert counts(session_factory) == (0, 0)


def test_registry_contains_solar_flares():
    assert JOBS["solar-flares"] is job.run


def test_run_source_is_the_registry_key():
    assert job.SOURCE == "solar-flares"
    assert job.SOURCE in JOBS


def test_cli_success_returns_zero(monkeypatch, capsys):
    monkeypatch.setitem(JOBS, "solar-flares", lambda: 9)

    assert cli.main(["ingest", "solar-flares"]) == 0
    assert "run 9" in capsys.readouterr().out
