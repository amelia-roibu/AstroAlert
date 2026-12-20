# jobul de eclipse pe o baza temporara; paginile NASA sunt simulate prin MockTransport

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.services.nasa_eclipses as nasa_eclipses
from app.database.connection import Base
from app.jobs import __main__ as cli
from app.jobs import eclipses as eclipse_job
from app.jobs.registry import JOBS
from app.models import AstronomicalEvent, EclipseDetail, IngestionRun
from app.services.nasa_errors import NasaUnavailableError

REAL_CLIENT = httpx.Client
HEADER = ("<tr><td>Calendar Date</td><td>TD</td><td>Type</td><td>Saros</td>"
          "<td>Mag</td><td>Duration</td><td>Region</td></tr>")


def page(rows: str) -> str:
    return f"<html><body><table>{HEADER}{rows}</table></body></html>"


def row(day: str, subtype: str, magnitude: str = "1.057") -> str:
    return (f"<tr><td>{day}</td><td>18:18:29</td><td>{subtype}</td><td>139</td>"
            f"<td>{magnitude}</td><td>04m28s</td><td>N. America</td></tr>")


# cate o eclipsa pe pagina, cu data diferita, ca cele 8 pagini sa nu se suprapuna
def html_for(url: str) -> str:
    kind = "SOLAR" if "SEdecade" in url else "LUNAR"
    decade = url[-9:-5]
    day = f"{decade} Jan {1 if kind == 'SOLAR' else 2:02d}"
    return page(row(day, "Total"))


@pytest.fixture
def session_factory(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'job.db'}")
    Base.metadata.create_all(bind=engine)
    yield sessionmaker(bind=engine, autoflush=False, autocommit=False)
    engine.dispose()


@pytest.fixture
def nasa(monkeypatch):
    # raspunde la fiecare pagina; pages[url] poate fi inlocuit din test
    state = {"requested": [], "overrides": {}}

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        state["requested"].append(url)
        override = state["overrides"].get(url)
        if isinstance(override, Exception):
            raise override
        return httpx.Response(200, text=override or html_for(url))

    monkeypatch.setattr(nasa_eclipses.httpx, "Client",
                        lambda **kwargs: REAL_CLIENT(transport=httpx.MockTransport(handler), **kwargs))
    return state


def runs(session_factory):
    with session_factory() as db:
        return db.query(IngestionRun).order_by(IngestionRun.id).all()


def event_count(session_factory):
    with session_factory() as db:
        return db.query(AstronomicalEvent).count(), db.query(EclipseDetail).count()


def test_all_eight_catalogs_are_requested(session_factory, nasa):
    eclipse_job.run(session_factory)

    expected = [url for catalogs in nasa_eclipses.NASA_CATALOGS.values() for url in catalogs.values()]
    assert len(expected) == 8
    assert sorted(nasa["requested"]) == sorted(expected)


def test_successful_run_records_counts(session_factory, nasa):
    run_id = eclipse_job.run(session_factory)

    (run,) = runs(session_factory)
    assert run.id == run_id
    assert (run.source, run.status) == ("eclipses", "succeeded")
    assert (run.records_fetched, run.records_inserted, run.records_updated) == (8, 8, 0)
    assert event_count(session_factory) == (8, 8)


def test_second_identical_run_changes_nothing(session_factory, nasa):
    eclipse_job.run(session_factory)

    eclipse_job.run(session_factory)

    _, second = runs(session_factory)
    assert (second.records_fetched, second.records_inserted, second.records_updated) == (8, 0, 0)
    assert event_count(session_factory) == (8, 8)


def test_changed_value_on_refresh_is_one_update(session_factory, nasa):
    eclipse_job.run(session_factory)
    url = nasa_eclipses.NASA_CATALOGS["solar"][2021]
    nasa["overrides"][url] = page(row("2021 Jan 01", "Total", magnitude="1.100"))

    eclipse_job.run(session_factory)

    _, second = runs(session_factory)
    assert (second.records_inserted, second.records_updated) == (0, 1)
    assert event_count(session_factory) == (8, 8)


def test_one_failing_page_fails_the_run_and_saves_nothing(session_factory, nasa):
    url = nasa_eclipses.NASA_CATALOGS["lunar"][2041]
    nasa["overrides"][url] = httpx.ConnectError("refused")

    with pytest.raises(NasaUnavailableError):
        eclipse_job.run(session_factory)

    (run,) = runs(session_factory)
    assert (run.status, run.error_type) == ("failed", "nasa_unavailable")
    assert event_count(session_factory) == (0, 0)


def test_invalid_page_is_a_parse_error(session_factory, nasa):
    nasa["overrides"][nasa_eclipses.NASA_CATALOGS["solar"][2031]] = "<html>no tables</html>"

    with pytest.raises(Exception):
        eclipse_job.run(session_factory)

    (run,) = runs(session_factory)
    assert (run.status, run.error_type) == ("failed", "parse_error")
    assert event_count(session_factory) == (0, 0)


def test_registry_contains_eclipses():
    assert JOBS["eclipses"] is eclipse_job.run


def test_cli_ingest_eclipses_with_mocked_catalogs(session_factory, nasa, monkeypatch, capsys):
    monkeypatch.setitem(JOBS, "eclipses", lambda: eclipse_job.run(session_factory))

    assert cli.main(["ingest", "eclipses"]) == 0
    assert "Import 'eclipses' finished" in capsys.readouterr().out
    assert event_count(session_factory) == (8, 8)
