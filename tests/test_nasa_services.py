# testeaza serviciile NASA direct, fara FastAPI: asa le vor folosi
# si functiile de import din Azure

from datetime import time

import httpx
import pytest

import app.services.nasa_eclipses as nasa_eclipses
from app.services.nasa_errors import NasaDataError, NasaResponseError, NasaUnavailableError

REAL_CLIENT = httpx.Client

ECLIPSE_HTML = """
<table>
    <tr><td>Calendar Date</td><td>TD of Greatest Eclipse</td><td>Eclipse Type</td>
        <td>Saros Series</td><td>Eclipse Magnitude</td><td>Central Duration</td>
        <td>Geographic Region of Eclipse Visibility</td></tr>
    <tr><td>2024 Apr 08</td><td>18:18:29</td><td>Total</td><td>139</td>
        <td>1.057</td><td>04m28s</td><td>N. America</td></tr>
</table>
"""


def use_nasa_handler(monkeypatch, module, handler):
    # httpx.MockTransport raspunde in locul serverului NASA, fara retea
    def client_factory(**kwargs):
        return REAL_CLIENT(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(module.httpx, "Client", client_factory)


def respond_with(response_kwargs):
    def handler(request):
        return httpx.Response(**response_kwargs)
    return handler


def refuse_connection(request):
    raise httpx.ConnectError("connection refused", request=request)


# ---------- cataloage de eclipse ----------

def test_fetch_eclipse_catalog_returns_events(monkeypatch):
    use_nasa_handler(monkeypatch, nasa_eclipses, respond_with({"status_code": 200, "text": ECLIPSE_HTML}))

    events = nasa_eclipses.fetch_eclipse_catalog("solar", 2024)

    assert len(events) == 1
    assert events[0].eclipse_subtype == "total"
    assert events[0].greatest_eclipse_td == time(18, 18, 29)


def test_fetch_eclipse_catalog_when_nasa_is_unreachable(monkeypatch):
    use_nasa_handler(monkeypatch, nasa_eclipses, refuse_connection)

    with pytest.raises(NasaUnavailableError):
        nasa_eclipses.fetch_eclipse_catalog("solar", 2024)


def test_fetch_eclipse_catalog_keeps_the_nasa_status_code(monkeypatch):
    use_nasa_handler(monkeypatch, nasa_eclipses, respond_with({"status_code": 404}))

    with pytest.raises(NasaResponseError) as error_info:
        nasa_eclipses.fetch_eclipse_catalog("solar", 2024)

    assert error_info.value.status_code == 404


@pytest.mark.parametrize("html", [
    "<html></html>",                                 # pagina fara tabel
    ECLIPSE_HTML.replace("139", "abc"),              # valoare care nu poate fi convertita
])
def test_fetch_eclipse_catalog_with_invalid_data(monkeypatch, html):
    use_nasa_handler(monkeypatch, nasa_eclipses, respond_with({"status_code": 200, "text": html}))

    with pytest.raises(NasaDataError):
        nasa_eclipses.fetch_eclipse_catalog("solar", 2024)


@pytest.mark.parametrize("year, decade", [(2020, 2020), (2021, 2021), (2030, 2021), (2031, 2031),
                                          (2040, 2031), (2041, 2041), (2050, 2041)])
def test_catalog_decade_at_the_decade_limits(year, decade):
    # cataloagele NASA acopera 2011-2020, 2021-2030 etc., deci anul care se
    # termina in 0 apartine deceniului anterior
    assert nasa_eclipses.get_catalog_decade(year) == decade


def test_every_supported_year_has_a_catalog():
    for year in range(2020, 2051):
        assert nasa_eclipses.get_catalog_url("solar", year)
        assert nasa_eclipses.get_catalog_url("lunar", year)


def test_second_60_is_rounded_to_the_next_minute(monkeypatch):
    # NASA scrie uneori secunda 60, care nu este o ora valida
    html = ECLIPSE_HTML.replace("18:18:29", "18:18:60")
    use_nasa_handler(monkeypatch, nasa_eclipses, respond_with({"status_code": 200, "text": html}))

    events = nasa_eclipses.fetch_eclipse_catalog("solar", 2024)

    assert events[0].greatest_eclipse_td == time(18, 19, 0)
