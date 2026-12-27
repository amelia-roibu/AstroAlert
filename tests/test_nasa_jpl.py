# clientul JPL (CAD + SBDB); fixture-urile sunt randuri reale descarcate pe 2026-12-28

import json
import logging
from copy import deepcopy
from datetime import date
from pathlib import Path

import httpx
import pytest

import app.services.nasa_jpl as jpl
from app.services.nasa_errors import NasaDataError, NasaResponseError, NasaUnavailableError

FIXTURES = Path(__file__).parent / "fixtures" / "jpl"
REAL_CLIENT = httpx.Client
START, END = date(2026, 11, 2), date(2027, 1, 10)


@pytest.fixture
def cad():
    return json.loads((FIXTURES / "cad_sample.json").read_text(encoding="utf-8"))


@pytest.fixture
def sbdb():
    return json.loads((FIXTURES / "sbdb_sample.json").read_text(encoding="utf-8"))


@pytest.fixture
def serve(monkeypatch):
    requests = []

    def _serve(cad_response, sbdb_response=None):
        def handler(request):
            requests.append(request)
            response = cad_response if request.url.path == "/cad.api" else sbdb_response
            if isinstance(response, Exception):
                raise response
            return response if isinstance(response, httpx.Response) else httpx.Response(200, json=response)

        monkeypatch.setattr(jpl.httpx, "Client",
                            lambda **kwargs: REAL_CLIENT(transport=httpx.MockTransport(handler), **kwargs))
        return requests

    return _serve


def fetch():
    return jpl.fetch_close_approaches(START, END)


def set_value(body, row, field, value):
    body["data"][row][body["fields"].index(field)] = value


def test_requests_ask_only_for_close_earth_approaches(serve, cad, sbdb):
    requests = serve(cad, sbdb)

    fetch()

    assert [request.url.path for request in requests] == ["/cad.api", "/sbdb_query.api"]
    assert dict(requests[0].url.params) == {"date-min": "2026-11-02", "date-max": "2027-01-10T23:59:59",
                                            "dist-max": "0.05", "body": "Earth", "fullname": "true"}
    assert dict(requests[1].url.params) == {"fields": "spkid,pdes,pha", "sb-group": "neo"}
    for request in requests:
        timeouts = request.extensions["timeout"]
        assert set(timeouts) == {"connect", "read", "write", "pool"}
        assert all(seconds is not None and 5 <= seconds <= 60 for seconds in timeouts.values())


def test_real_rows_become_events(serve, cad, sbdb):
    serve(cad, sbdb)

    zoozve, kf54, yp = fetch()

    assert (zoozve.id, zoozve.name) == ("20524522", "524522 Zoozve (2002 VE68)")
    assert zoozve.external_id == "2002 VE68:2026-11-02T19:10"
    assert (yp.id, yp.name, yp.external_id) == ("54691096", "(2026 YP)", "2026 YP:2026-12-27T10:04")
    assert yp.event_date == yp.close_approach_date == date(2026, 12, 27)
    assert (yp.source, yp.orbiting_body) == ("NASA JPL CAD", "Earth")
    assert [event.is_potentially_hazardous for event in (zoozve, kf54, yp)] == [True, True, False]
    # 0.00362941109249828 au si 2.32181868883949 km/s
    assert yp.miss_distance_km == pytest.approx(542_952.2, abs=1)
    assert yp.relative_velocity_km_h == pytest.approx(8358.55, abs=0.01)


@pytest.mark.parametrize("name, distance_km, velocity_km_h, diameter_km", [
    ("524522 Zoozve (2002 VE68)", 6018477.428131403, 31382.3290262463, 0.4634895841),
    ("(2001 KF54)", 7243783.810090054, 59129.6818513432, 0.648694146),
])
def test_values_agree_with_neows(serve, cad, sbdb, name, distance_km, velocity_km_h, diameter_km):
    # raspunsul NeoWs din 2026-12-28 pentru aceleasi apropieri: verifica unitatile si formula
    # diametrului; nu este o masuratoare independenta, orbitele vin tot de la JPL.
    # la 2001 KF54 distanta difera cu 60 km (0,0008%), probabil din cauza unei orbite mai vechi in NeoWs
    serve(cad, sbdb)

    event = next(event for event in fetch() if event.name == name)

    assert event.miss_distance_km == pytest.approx(distance_km, rel=1e-4)
    assert event.relative_velocity_km_h == pytest.approx(velocity_km_h, rel=1e-4)
    # NeoWs foloseste H cu alta rotunjire
    assert event.estimated_diameter_km == pytest.approx(diameter_km, rel=0.02)


@pytest.mark.parametrize("designation, full_name, expected", [
    ("2026 YP", "(2026 YP)", "2026 YP"),
    ("900001", "900001 (2026 YP)", "2026 YP"),
    ("433", "433 Eros (A898 PA)", "A898 PA"),
    ("1", "1 Ceres", "1"),
])
def test_designation_is_the_same_after_numbering(designation, full_name, expected):
    assert jpl.stable_designation(designation, full_name) == expected


def test_no_approaches_is_an_empty_list(serve):
    # raspunsul real fara rezultate nu are "fields" si "data"; SBDB nu mai este intrebat
    requests = serve({"signature": {"version": "1.5", "source": "NASA/JPL SBDB Close Approach Data API"}, "count": 0})

    assert fetch() == []
    assert len(requests) == 1


@pytest.mark.parametrize("break_data", [
    lambda cad, sbdb: set_value(cad, 2, "h", None),
    lambda cad, sbdb: set_value(sbdb, 0, "pha", None),
    lambda cad, sbdb: set_value(sbdb, 0, "pdes", "another"),
])
def test_incomplete_asteroid_is_skipped_with_a_warning(serve, cad, sbdb, caplog, break_data):
    break_data(cad, sbdb)
    serve(cad, sbdb)

    with caplog.at_level(logging.WARNING):
        events = fetch()

    assert [event.name for event in events] == ["524522 Zoozve (2002 VE68)", "(2001 KF54)"]
    assert "2026 YP" in caplog.text


def test_no_complete_asteroid_at_all_is_an_error(serve, cad, sbdb):
    # altfel un raspuns SBDB gol ar parea un import reusit
    serve(cad, {"count": 0})

    with pytest.raises(NasaDataError):
        fetch()


@pytest.mark.parametrize("field, value", [
    ("cd", "2026-12-27 10:04"), ("cd", None), ("dist", "far"), ("dist", "nan"), ("dist", "0"),
    ("dist", None), ("v_rel", "-1"), ("v_rel", None), ("h", "inf"), ("h", "bright"),
    ("fullname", None), ("fullname", "   "),
])
def test_invalid_value_fails_the_whole_import(serve, cad, sbdb, field, value):
    set_value(cad, 1, field, value)
    serve(cad, sbdb)

    with pytest.raises(NasaDataError):
        fetch()


@pytest.mark.parametrize("change", [
    lambda body: body.pop("count"),
    lambda body: body.pop("fields"),
    lambda body: body.pop("data"),
    lambda body: body.update(count="many"),
    lambda body: body.update(count=4),          # lista incompleta
    lambda body: body["data"][0].pop(),         # rand mai scurt decat fields
    lambda body: body["data"][0].append("x"),   # rand mai lung
    lambda body: body["fields"].__setitem__(0, "other"),
])
@pytest.mark.parametrize("broken", ["cad", "sbdb"])
def test_unexpected_format_is_a_data_error(serve, cad, sbdb, change, broken):
    bodies = {"cad": deepcopy(cad), "sbdb": deepcopy(sbdb)}
    change(bodies[broken])
    serve(bodies["cad"], bodies["sbdb"])

    with pytest.raises(NasaDataError):
        fetch()


@pytest.mark.parametrize("failing", ["cad", "sbdb"])
@pytest.mark.parametrize("response, error", [
    (httpx.ConnectError("refused"), NasaUnavailableError),
    (httpx.ReadTimeout("timed out"), NasaUnavailableError),
    (httpx.ConnectTimeout("timed out"), NasaUnavailableError),
    (httpx.Response(200, content=b"not json"), NasaDataError),
    (httpx.Response(200, json=[]), NasaDataError),
])
def test_transport_and_json_errors(serve, cad, sbdb, failing, response, error):
    serve(response if failing == "cad" else cad, response if failing == "sbdb" else sbdb)

    with pytest.raises(error):
        fetch()


@pytest.mark.parametrize("failing", ["cad", "sbdb"])
@pytest.mark.parametrize("status_code", [302, 400, 429, 503])
def test_status_code_is_kept(serve, cad, sbdb, failing, status_code):
    response = httpx.Response(status_code)
    serve(response if failing == "cad" else cad, response if failing == "sbdb" else sbdb)

    with pytest.raises(NasaResponseError) as error_info:
        fetch()

    assert error_info.value.status_code == status_code


@pytest.mark.network
def test_real_jpl_returns_the_apophis_approach_of_2029():
    events = jpl.fetch_close_approaches(date(2029, 4, 13), date(2029, 4, 13))

    apophis = next(event for event in events if "Apophis" in event.name)
    assert apophis.external_id.startswith("2004 MN4:2029-04-13T21:4")
    assert apophis.miss_distance_km == pytest.approx(38_000, abs=300)
    assert apophis.is_potentially_hazardous
