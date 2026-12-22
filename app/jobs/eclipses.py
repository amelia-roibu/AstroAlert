# jobul de import al eclipselor: descarca toate cele 8 cataloage NASA (solar si lunar,
# cate 4 decenii) si le salveaza dintr-o singura tranzactie
# acelasi cod va fi apelat si de functia Azure; nu depinde de routere

import logging

from app.database.connection import SessionLocal
from app.schemas.eclipse import EclipseEvent
from app.services.ingestion_runs import SessionFactory, fail_run, finish_run, start_run
from app.services.nasa_eclipses import NASA_CATALOGS, fetch_eclipse_catalog
from app.services.persistence import persist_eclipse_events

logger = logging.getLogger(__name__)

# numele sursei din registry (app/jobs/registry.py); apare in ingestion_runs.source
SOURCE = "eclipses"


def run(session_factory: SessionFactory = SessionLocal,
        run_id: int | None = None) -> int:
    # returneaza id-ul rularii; la orice eroare o marcheaza "failed" si o re-ridica
    # run_id = o rulare deja preluata de worker; altfel se creeaza una noua
    if run_id is None:
        run_id = start_run(SOURCE, session_factory)
    try:
        # descarcam intai toate paginile: daca una esueaza, nu se salveaza nimic
        events: list[EclipseEvent] = []
        for eclipse_type, catalogs in NASA_CATALOGS.items():
            for decade in catalogs:
                # cheia decadei este un an acoperit de pagina respectiva
                events.extend(fetch_eclipse_catalog(eclipse_type, decade))

        # sesiunea importului e separata de cele folosite pentru evidenta rularii
        with session_factory() as db:
            result = persist_eclipse_events(db, events)
        finish_run(run_id, len(events), result, session_factory)
    except Exception as error:
        logger.exception("Eclipse import failed (run %s)", run_id)
        fail_run(run_id, error, session_factory)
        raise
    return run_id
