# clientul DONKI (FLR) cu raspunsuri simulate prin httpx.MockTransport

import json
from datetime import date
from pathlib import Path

import httpx
import pytest

import app.services.nasa_donki as donki
from app.core.config import DONKI_BASE_URL
from app.services.ingestion_runs import classify_error
from app.services.nasa_donki import DONKI_SOURCE, fetch_solar_flares
from app.services.nasa_errors import NasaDataError, NasaResponseError, NasaUnavailableError

REAL_CLIENT = httpx.Client
SAMPLE = json.loads((Path(__file__).parent / "fixtures" / "donki" / "flr_sample.json").read_text())
DAY = date(2024, 5, 14)


def use_handler(monkeypatch, handler):
    requests = []

    def recording(request):
        requests.append(request)
        return handler(request)

    def client_factory(**kwargs):
        return REAL_CLIENT(transport=httpx.MockTransport(recording), **kwargs)

    monkeypatch.setattr(donki.httpx, "Client", client_factory)
    return requests


def respond(monkeypatch, **response_kwargs):
    return use_handler(monkeypatch, lambda request: httpx.Response(**response_kwargs))


def record(**changes):
    base = dict(SAMPLE[4])
    base.update(changes)
    return base


def without(key):
    base = dict(SAMPLE[4])
    del base[key]
    return base


def test_source_name():
    assert DONKI_SOURCE == "NASA DONKI"


def test_request_url_and_exact_params(monkeypatch):
    requests = respond(monkeypatch, status_code=200, json=[])

    fetch_solar_flares(date(2024, 5, 1), date(2024, 5, 31))

    (request,) = requests
    assert str(request.url).split("?")[0] == f"{DONKI_BASE_URL}/FLR"
    assert dict(request.url.params) == {"startDate": "2024-05-01", "endDate": "2024-05-31",
                                        "catalog": "M2M_CATALOG", "version": "Latest"}
    assert "api_key" not in request.url.params


def test_empty_list_is_valid(monkeypatch):
    respond(monkeypatch, status_code=200, json=[])

    assert fetch_solar_flares(DAY, DAY) == []


def test_parses_the_x8_7_record(monkeypatch):
    respond(monkeypatch, status_code=200, json=SAMPLE)

    events = fetch_solar_flares(date(2024, 4, 15), date(2024, 5, 14))

    assert len(events) == len(SAMPLE)
    flare = next(e for e in events if e.id == "2024-05-14T16:46:00-FLR-001")
    assert flare.name == "X8.7 solar flare (AR 13664)"
    assert flare.source == "NASA DONKI"
    assert flare.event_date == date(2024, 5, 14)
    assert flare.class_type == "X8.7"
    assert flare.class_letter == "X"
    assert flare.class_magnitude == pytest.approx(8.7)
    assert flare.active_region == 13664
    assert (flare.begin_time.hour, flare.begin_time.minute) == (16, 46)
    assert (flare.peak_time.hour, flare.peak_time.minute) == (16, 51)
    assert (flare.end_time.hour, flare.end_time.minute) == (17, 2)


def test_times_are_naive_utc(monkeypatch):
    respond(monkeypatch, status_code=200, json=SAMPLE)

    for flare in fetch_solar_flares(date(2024, 4, 15), date(2024, 5, 14)):
        assert flare.begin_time.tzinfo is None
        assert flare.peak_time.tzinfo is None
        assert flare.end_time is None or flare.end_time.tzinfo is None


def test_null_end_time_and_region_are_preserved(monkeypatch):
    respond(monkeypatch, status_code=200, json=SAMPLE)

    events = fetch_solar_flares(date(2024, 4, 15), date(2024, 5, 14))

    open_flare = next(e for e in events if e.id == "2021-10-07T13:17:00-FLR-001")
    assert open_flare.end_time is None
    assert open_flare.active_region is None
    assert open_flare.name == "B2.6 solar flare"


def test_id_is_flr_id_not_begin_time(monkeypatch):
    respond(monkeypatch, status_code=200, json=SAMPLE)

    events = fetch_solar_flares(date(2024, 4, 15), date(2024, 5, 14))

    early = next(e for e in events if e.id == "2012-03-07T00:00:00-FLR-001")
    assert (early.begin_time.hour, early.begin_time.minute) == (0, 2)
    assert early.event_date == date(2012, 3, 7)


# ---------- erori HTTP ----------

@pytest.mark.parametrize("status, expected", [(400, "unexpected_error"), (404, "unexpected_error"),
                                              (429, "nasa_rate_limited"),
                                              (401, "configuration_error"),
                                              (403, "configuration_error"),
                                              (500, "nasa_unavailable"),
                                              (503, "nasa_unavailable")])
def test_http_errors_become_response_errors(monkeypatch, status, expected):
    respond(monkeypatch, status_code=status, text="error")

    with pytest.raises(NasaResponseError) as error_info:
        fetch_solar_flares(DAY, DAY)

    assert error_info.value.status_code == status
    assert classify_error(error_info.value) == expected


def test_timeout_is_unavailable(monkeypatch):
    def handler(request):
        raise httpx.ReadTimeout("timed out", request=request)

    use_handler(monkeypatch, handler)

    with pytest.raises(NasaUnavailableError):
        fetch_solar_flares(DAY, DAY)


def test_connection_error_is_unavailable(monkeypatch):
    def handler(request):
        raise httpx.ConnectError("refused", request=request)

    use_handler(monkeypatch, handler)

    with pytest.raises(NasaUnavailableError):
        fetch_solar_flares(DAY, DAY)


# ---------- date invalide ----------

def test_invalid_json_is_data_error(monkeypatch):
    respond(monkeypatch, status_code=200, text="<html>not json</html>")

    with pytest.raises(NasaDataError):
        fetch_solar_flares(DAY, DAY)


@pytest.mark.parametrize("body", [{"flrID": "x"}, ["text"], [1], [None], "FLR"])
def test_wrong_body_shape_is_data_error(monkeypatch, body):
    respond(monkeypatch, status_code=200, json=body)

    with pytest.raises(NasaDataError):
        fetch_solar_flares(DAY, DAY)


@pytest.mark.parametrize("bad", [
    without("flrID"),
    without("classType"),
    without("beginTime"),
    without("peakTime"),
    record(classType="Q1.0"),
    record(classType="M0"),
    record(classType=None),
    record(flrID=None),
    record(beginTime="not a time"),
    record(peakTime=None),
])
def test_invalid_record_is_data_error(monkeypatch, bad):
    respond(monkeypatch, status_code=200, json=[bad])

    with pytest.raises(NasaDataError):
        fetch_solar_flares(DAY, DAY)


# ---------- interval ----------

def test_range_of_exactly_60_days_is_accepted(monkeypatch):
    requests = respond(monkeypatch, status_code=200, json=[])

    fetch_solar_flares(date(2026, 10, 24), date(2026, 12, 23))

    assert len(requests) == 1


def test_range_over_60_days_is_rejected_without_request(monkeypatch):
    requests = respond(monkeypatch, status_code=200, json=[])

    with pytest.raises(ValueError):
        fetch_solar_flares(date(2026, 10, 24), date(2026, 12, 24))

    assert requests == []


def test_end_before_start_is_rejected_without_request(monkeypatch):
    requests = respond(monkeypatch, status_code=200, json=[])

    with pytest.raises(ValueError):
        fetch_solar_flares(date(2026, 12, 2), date(2026, 12, 1))

    assert requests == []
