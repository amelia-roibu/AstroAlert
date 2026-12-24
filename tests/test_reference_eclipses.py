# valori de referinta pentru eclipse: tabelele NASA reale trec prin client si
# parser, iar rezultatul se compara cu USNO si cu valori citite din pagina

import json
import re
from datetime import date, time
from pathlib import Path

import httpx
import pytest

import app.services.nasa_eclipses as nasa_eclipses

REAL_CLIENT = httpx.Client
REFERENCE = Path(__file__).parent / "reference"
FIXTURES = Path(__file__).parent / "fixtures" / "eclipses"
PROVENANCE_KEYS = {"source", "url", "retrieved", "period", "fields", "units", "tolerance", "limitations"}

USNO = json.loads((REFERENCE / "usno_solar_eclipses.json").read_text(encoding="utf-8"))
LUNAR_HTML = (FIXTURES / "LEdecade2011.html").read_text(encoding="utf-8")

# numele USNO pentru tipurile NASA
USNO_TYPES = {"total": "Total", "annular": "Annular", "partial": "Partial", "hybrid": "Annular-Total"}

MONTH_NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
LUNAR_LINK_TYPES = {"T": "total", "P": "partial", "N": "penumbral"}


def fetch(monkeypatch, eclipse_type, year, html=None):
    # raspunde cu tabelul salvat al paginii cerute efectiv de client
    def handler(request):
        page = request.url.path.rsplit("/", 1)[1]
        text = html if html is not None else (FIXTURES / page).read_text(encoding="utf-8")
        return httpx.Response(200, text=text)

    def client_factory(**kwargs):
        return REAL_CLIENT(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(nasa_eclipses.httpx, "Client", client_factory)
    return nasa_eclipses.fetch_eclipse_catalog(eclipse_type, year)


@pytest.fixture
def solar(monkeypatch):
    # 2020 este cheia paginii 2011-2020
    return [event for year in (2020, 2021, 2031, 2041) for event in fetch(monkeypatch, "solar", year)]


@pytest.fixture
def lunar(monkeypatch):
    return fetch(monkeypatch, "lunar", 2020)


def test_every_reference_file_documents_its_provenance():
    paths = [*sorted(REFERENCE.glob("*.json")), FIXTURES / "provenance.json",
             FIXTURES.parent / "donki" / "flr_reference_2026.json"]
    assert len(paths) >= 7
    for path in paths:
        provenance = json.loads(path.read_text(encoding="utf-8"))["provenance"]
        assert set(provenance) == PROVENANCE_KEYS, path.name
        assert all(provenance.values()), path.name
        date.fromisoformat(provenance["retrieved"])


# ---------- eclipse solare fata de USNO ----------

def test_solar_eclipse_dates_match_usno(solar):
    expected = [date.fromisoformat(item["date"]) for item in USNO["eclipses"]]

    assert len(expected) == 90
    assert sorted(event.event_date for event in solar) == sorted(expected)


def test_solar_eclipse_types_match_usno(solar):
    expected = {item["date"]: item["type"] for item in USNO["eclipses"]}

    assert {event.event_date.isoformat(): USNO_TYPES[event.eclipse_subtype] for event in solar} == expected


def test_hybrid_eclipses_are_the_five_usno_annular_total_ones(solar):
    assert [event.event_date.isoformat() for event in solar if event.eclipse_subtype == "hybrid"] == [
        "2013-11-03", "2023-04-20", "2031-11-14", "2049-11-25", "2050-05-20"]


# ---------- eclipse lunare fata de linkurile si valorile din pagina ----------

def test_lunar_dates_and_types_match_the_links_of_the_page(lunar):
    # numele fisierului (LE2011Jun15T.pdf) repeta data si tipul, independent de celule
    links = re.findall(r"/LE(\d{4})([A-Z][a-z]{2})(\d{2})([TPN])\.pdf", LUNAR_HTML)
    expected = [(date(int(year), MONTH_NAMES.index(month) + 1, int(day)), LUNAR_LINK_TYPES[letter])
                for year, month, day, letter in links]

    assert len(expected) == 23
    assert {day.month for day, _ in expected} == set(range(1, 13))
    assert [(event.event_date, event.eclipse_subtype) for event in lunar] == expected


def test_lunar_catalog_urls_are_lunar_pages():
    # paginile lunare de dupa 2020 nu sunt salvate, deci se verifica macar adresele
    urls = {key: url.rsplit("/", 1)[1] for key, url in nasa_eclipses.NASA_CATALOGS["lunar"].items()}
    assert urls == {2020: "LEdecade2011.html", 2021: "LEdecade2021.html", 2031: "LEdecade2031.html",
                    2041: "LEdecade2041.html"}


@pytest.mark.parametrize("day, magnitude", [
    ("2012-11-28", -0.187),
    ("2013-05-25", -0.934),
    ("2017-02-11", -0.035),
    ("2020-06-05", -0.405),
])
def test_penumbral_magnitudes_stay_negative(lunar, day, magnitude):
    # o magnitudine umbrala negativa = Luna nu atinge umbra
    assert {event.event_date.isoformat(): event.magnitude for event in lunar}[day] == magnitude


# valori citite direct din paginile NASA; o coloana mutata schimba macar una
@pytest.mark.parametrize("catalog, day, expected", [
    ("lunar", "2011-06-15", (time(20, 13, 43), "total", 130, 1.700, "03h39m 01h40m",
                             "S.America, Europe, Africa, Asia, Aus.")),
    ("lunar", "2020-01-10", (time(19, 11, 11), "penumbral", 144, -0.116, None,
                             "Europe, Africa, Asia, Aus.")),
    ("solar", "2011-01-04", (time(8, 51, 42), "partial", 151, 0.858, None,
                             "Europe, Africa, c Asia")),
    ("solar", "2031-11-14", (time(21, 7, 30), "hybrid", 143, 1.011, "01m08s",
                             "Pacific, s US, C. America, nw S. America [Hybrid: Pacific, Panama]")),
])
def test_every_column_of_known_rows(request, catalog, day, expected):
    events = {event.event_date.isoformat(): event for event in request.getfixturevalue(catalog)}
    event = events[day]

    region = " ".join(event.visibility_regions.split())
    assert (event.greatest_eclipse_td, event.eclipse_subtype, event.saros_number,
            event.magnitude, event.duration, region) == expected


@pytest.mark.parametrize("cells", [6, 8])
def test_rows_with_a_wrong_number_of_cells_are_skipped(monkeypatch, lunar, cells):
    values = ["2015 Jan 01", "12:00:00", "Total", "130", "1.000", "03h00m", "Asia", "extra"][:cells]
    row = "<tr>" + "".join(f"<td>{value}</td>" for value in values) + "</tr>"
    html = LUNAR_HTML.replace("<tbody>", f"<tbody>{row}", 1)
    assert row in html

    assert fetch(monkeypatch, "lunar", 2020, html) == lunar
