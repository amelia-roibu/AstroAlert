# clientul fetch_cmes (cu raspunsuri simulate prin httpx.MockTransport) si jobul "cmes"
# pe o baza temporara

import json
from datetime import date, datetime
from pathlib import Path

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

import app.services.nasa_donki as donki
from app.core.config import DONKI_BASE_URL
from app.database.connection import Base
from app.jobs import __main__ as cli
from app.jobs import cmes as job
from app.jobs import solar_flares
from app.jobs.registry import JOBS
from app.models import AstronomicalEvent, CmeDetail, IngestionRun
from app.services.ingestion_runs import classify_error
from app.services.nasa_donki import fetch_cmes
from app.services.nasa_errors import (NasaConfigurationError, NasaDataError, NasaResponseError,
                                      NasaUnavailableError)
from app.services.persistence import persist_cme_events as real_persist

REAL_CLIENT = httpx.Client
FIXTURES = Path(__file__).parent / "fixtures" / "donki"
SAMPLE = json.loads((FIXTURES / "cme_sample.json").read_text())
REVISED = json.loads((FIXTURES / "cme_revised.json").read_text())
TODAY = date(2026, 12, 22)
DAY = date(2024, 5, 8)


@pytest.fixture
def donki_requests(monkeypatch):
    # cererile primite de "server"; raspunsul se schimba prin state["handler"]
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


def entry(**changes):
    base = {"activityID": "2024-05-08T12:24:00-CME-001", "startTime": "2024-05-08T12:24Z",
            "cmeAnalyses": []}
    base.update(changes)
    return base


def without(key):
    base = entry()
    del base[key]
    return base


# ---------- client ----------

def test_request_url_and_exact_params(donki_requests):
    answer(donki_requests, status_code=200, json=[])

    fetch_cmes(date(2024, 5, 1), date(2024, 5, 31))

    (request,) = donki_requests["requests"]
    assert str(request.url).split("?")[0] == f"{DONKI_BASE_URL}/CME"
    assert dict(request.url.params) == {"startDate": "2024-05-01", "endDate": "2024-05-31",
                                        "catalog": "ALL", "version": "Latest"}
    assert "api_key" not in request.url.params


def test_empty_list_is_valid(donki_requests):
    answer(donki_requests, status_code=200, json=[])

    assert fetch_cmes(DAY, DAY) == []


def test_parses_the_whole_sample(donki_requests):
    events = fetch_cmes(date(2024, 5, 1), date(2024, 5, 31))

    assert len(events) == len(SAMPLE) == 11
    assert [e.id for e in events] == [c["activityID"] for c in SAMPLE]
    event = next(e for e in events if e.id == "2024-05-08T12:24:00-CME-001")
    assert event.name == "CME 2024-05-08 12:24 UTC"
    assert event.source == "NASA DONKI"
    assert event.event_date == date(2024, 5, 8)
    assert event.start_time == datetime(2024, 5, 8, 12, 24)


def test_start_time_is_naive_utc(donki_requests):
    answer(donki_requests, status_code=200, json=[entry(startTime="2024-05-08T23:59Z")])

    (event,) = fetch_cmes(DAY, DAY)

    assert event.start_time == datetime(2024, 5, 8, 23, 59)
    assert event.start_time.tzinfo is None
    assert event.event_date == date(2024, 5, 8)
    assert event.name == "CME 2024-05-08 23:59 UTC"


@pytest.mark.parametrize("variant", ["missing", "null", "empty"])
def test_cme_without_analyses_has_null_analysis_fields(donki_requests, variant):
    body = entry()
    if variant == "missing":
        del body["cmeAnalyses"]
    elif variant == "null":
        body["cmeAnalyses"] = None
    answer(donki_requests, status_code=200, json=[body])

    (event,) = fetch_cmes(DAY, DAY)

    assert event.earth_impact == "not_modeled"
    assert event.earth_impact_predicted is None
    for field in ("speed_km_s", "half_angle_deg", "cme_type", "analysis_feature_code",
                  "analysis_submission_time", "earth_arrival_time",
                  "earth_impact_model_completion_time", "earth_impact_simulation_id",
                  "earth_impact_simulation_au", "earth_impact_feature_code"):
        assert getattr(event, field) is None, field


@pytest.mark.parametrize("start, end", [
    (date(2024, 5, 1), date(2024, 4, 30)),
    (date(2024, 1, 1), date(2024, 3, 2)),
])
def test_invalid_range_raises_before_any_request(donki_requests, start, end):
    with pytest.raises(ValueError):
        fetch_cmes(start, end)

    assert donki_requests["requests"] == []


def test_sixty_day_range_is_accepted(donki_requests):
    answer(donki_requests, status_code=200, json=[])

    assert fetch_cmes(date(2024, 1, 1), date(2024, 3, 1)) == []
    assert len(donki_requests["requests"]) == 1


@pytest.mark.parametrize("status, error_type", [
    (400, "unexpected_error"),
    (404, "unexpected_error"),
    (401, "configuration_error"),
    (403, "configuration_error"),
    (429, "nasa_rate_limited"),
    (500, "nasa_unavailable"),
    (503, "nasa_unavailable"),
])
def test_http_errors_are_classified(donki_requests, status, error_type):
    answer(donki_requests, status_code=status, text="no")

    with pytest.raises(NasaResponseError) as caught:
        fetch_cmes(DAY, DAY)

    assert caught.value.status_code == status
    assert classify_error(caught.value) == error_type


@pytest.mark.parametrize("error", [httpx.ConnectError("refused"), httpx.ReadTimeout("slow")])
def test_network_failures_are_nasa_unavailable(donki_requests, error):
    def fail(request):
        raise error

    donki_requests["handler"] = fail

    with pytest.raises(NasaUnavailableError) as caught:
        fetch_cmes(DAY, DAY)

    assert classify_error(caught.value) == "nasa_unavailable"


@pytest.mark.parametrize("body", [
    {"not": "a list"},
    "text",
    42,
    None,
    ["not a dict"],
    [entry(), 5],
    [without("activityID")],
    [entry(activityID=None)],
    [entry(activityID="")],
    [entry(activityID="   ")],
    [entry(activityID=123)],
    [without("startTime")],
    [entry(startTime=None)],
    [entry(startTime="yesterday")],
    [entry(startTime="2024-05-08")],
    [entry(startTime=12345)],
])
def test_invalid_bodies_raise_data_error(donki_requests, body):
    answer(donki_requests, status_code=200, json=body)

    with pytest.raises(NasaDataError) as caught:
        fetch_cmes(DAY, DAY)

    assert classify_error(caught.value) == "parse_error"


def test_body_that_is_not_json_raises_data_error(donki_requests):
    answer(donki_requests, status_code=200, text="not json")

    with pytest.raises(NasaDataError):
        fetch_cmes(DAY, DAY)


# ---------- job ----------

@pytest.fixture
def session_factory(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'job.db'}")
    Base.metadata.create_all(bind=engine)
    yield sessionmaker(bind=engine, autoflush=False, autocommit=False)
    engine.dispose()


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    monkeypatch.setattr(job, "utc_today", lambda: TODAY)


def counts(session_factory):
    with session_factory() as db:
        return tuple(db.query(model).count() for model in (AstronomicalEvent, CmeDetail))


def runs(session_factory):
    with session_factory() as db:
        return db.query(IngestionRun).order_by(IngestionRun.id).all()


def test_successful_run_records_counts(session_factory, donki_requests):
    run_id = job.run(session_factory)

    (run,) = runs(session_factory)
    assert run.id == run_id
    assert (run.source, run.status) == ("cmes", "succeeded")
    assert (run.records_fetched, run.records_inserted, run.records_updated) == (11, 11, 0)
    assert counts(session_factory) == (11, 11)


def test_second_run_changes_nothing(session_factory, donki_requests):
    job.run(session_factory)

    job.run(session_factory)

    first, second = runs(session_factory)
    assert (second.status, second.records_fetched) == ("succeeded", 11)
    assert (second.records_inserted, second.records_updated) == (0, 0)
    assert counts(session_factory) == (11, 11)


def test_revised_analysis_counts_one_update(session_factory, donki_requests):
    job.run(session_factory)
    answer(donki_requests, status_code=200, json=REVISED)

    job.run(session_factory)

    second = runs(session_factory)[1]
    assert (second.status, second.records_fetched) == ("succeeded", 11)
    assert (second.records_inserted, second.records_updated) == (0, 1)
    with session_factory() as db:
        row = db.query(AstronomicalEvent).filter_by(
            external_id="2024-05-08T12:24:00-CME-001").one()
        assert row.cme_detail.speed_km_s == 777.0


def test_empty_response_succeeds_with_zero(session_factory, donki_requests):
    answer(donki_requests, status_code=200, json=[])

    job.run(session_factory)

    (run,) = runs(session_factory)
    assert run.status == "succeeded"
    assert (run.records_fetched, run.records_inserted, run.records_updated) == (0, 0, 0)
    assert counts(session_factory) == (0, 0)


@pytest.mark.parametrize("response, error, error_type", [
    (dict(status_code=200, text="not json"), NasaDataError, "parse_error"),
    (dict(status_code=200, json=[{"startTime": "2024-05-08T12:24Z"}]), NasaDataError, "parse_error"),
    (dict(status_code=429, text="slow down"), NasaResponseError, "nasa_rate_limited"),
    (dict(status_code=503, text="down"), NasaResponseError, "nasa_unavailable"),
    (dict(status_code=401, text="no"), NasaResponseError, "configuration_error"),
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

    monkeypatch.setattr(job, "persist_cme_events", persist_with_failing_commit)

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
                                        "catalog": "ALL", "version": "Latest"}


@pytest.mark.parametrize("days", [0, 61, -1])
def test_days_out_of_range_fail_before_any_request(session_factory, donki_requests, days):
    with pytest.raises(NasaConfigurationError):
        job.run(session_factory, days=days)

    assert donki_requests["requests"] == []
    (run,) = runs(session_factory)
    assert (run.status, run.error_type) == ("failed", "configuration_error")
    assert counts(session_factory) == (0, 0)


def test_registry_contains_cmes_and_keeps_the_other_jobs():
    assert JOBS["cmes"] is job.run
    assert JOBS["solar-flares"] is solar_flares.run
    for source in ("neo", "eclipses", "meteor-showers"):
        assert source in JOBS


def test_run_source_is_the_registry_key():
    assert job.SOURCE == "cmes"
    assert job.SOURCE in JOBS


def test_cli_success_returns_zero(monkeypatch, capsys):
    monkeypatch.setitem(JOBS, "cmes", lambda: 9)

    assert cli.main(["ingest", "cmes"]) == 0
    assert "run 9" in capsys.readouterr().out
