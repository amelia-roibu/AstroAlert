# un import NEO esuat, din linia de comanda si din worker: motivul este usor de gasit,
# iar httpx nu umple logurile cu fiecare cerere

import logging
from functools import partial

import httpx
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

import app.services.nasa_jpl as nasa_jpl
import app.worker as worker_module
from app.database.connection import Base
from app.jobs import __main__ as cli
from app.jobs import neo as neo_job
from app.jobs.registry import JOBS
from app.models import IngestionRun
from app.worker import SCHEDULES, Worker

REAL_CLIENT = httpx.Client


@pytest.fixture
def session_factory(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'runs.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    monkeypatch.setitem(JOBS, "neo", partial(neo_job.run, session_factory=factory))
    yield factory
    engine.dispose()


def last_run(session_factory) -> IngestionRun | None:
    with session_factory() as session:
        return session.scalars(select(IngestionRun)).first()


def run_with_cli(session_factory, monkeypatch):
    assert cli.main(["ingest", "neo"]) == 1


def run_with_worker(session_factory, monkeypatch):
    # worker-ul real, doar cu sursa neo; se opreste dupa ce importul de la pornire a esuat
    class StopAfterTheImport:
        @staticmethod
        def sleep(seconds):
            run = last_run(session_factory)
            if run is not None and run.status == "failed":
                raise KeyboardInterrupt

    monkeypatch.setattr(worker_module, "SCHEDULES", {"neo": SCHEDULES["neo"]})
    monkeypatch.setattr(worker_module, "Worker", lambda: Worker(session_factory))
    monkeypatch.setattr(worker_module, "time", StopAfterTheImport)
    assert worker_module.main() == 0


def respond_with(status_code):
    return lambda request: httpx.Response(status_code)


def refuse_connection(request):
    raise httpx.ConnectError("connection refused", request=request)


@pytest.mark.parametrize("run_import", [run_with_cli, run_with_worker])
@pytest.mark.parametrize("handler, expected", [
    (respond_with(302), "HTTP status 302"),
    (respond_with(403), "HTTP status 403"),
    (respond_with(429), "HTTP status 429"),
    (respond_with(503), "HTTP status 503"),
    (refuse_connection, "could not be reached"),
])
def test_failed_neo_import_is_easy_to_diagnose(run_import, handler, expected, session_factory,
                                                       monkeypatch, caplog):
    requests = []

    def record_request(request):
        requests.append(str(request.url))
        return handler(request)

    monkeypatch.setattr(nasa_jpl.httpx, "Client",
                        lambda **kwargs: REAL_CLIENT(transport=httpx.MockTransport(record_request), **kwargs))
    caplog.set_level(logging.INFO)
    # nivelul implicit al httpx, ca testul sa verifice si setarea facuta de comanda
    caplog.set_level(logging.NOTSET, logger="httpx")

    run_import(session_factory, monkeypatch)

    assert len(requests) == 1
    # un singur motiv, in log si in evidenta rularilor
    assert "Traceback" in caplog.text
    assert expected in caplog.text
    assert expected in last_run(session_factory).error_message
    assert "HTTP Request:" not in caplog.text
