# jobul de import NEO: descarca apropierile de Pamant de la NASA JPL si le salveaza
# acelasi cod va fi apelat si de functia Azure; nu depinde de routere

import logging
from datetime import timedelta

from app.core.dates import utc_today
from app.database.connection import SessionLocal
from app.services.ingestion_runs import SessionFactory, fail_run, finish_run, start_run
from app.services.nasa_jpl import fetch_close_approaches
from app.services.persistence import persist_neo_events

logger = logging.getLogger(__name__)

# numele sursei din registry (app/jobs/registry.py); apare in ingestion_runs.source,
# ca o cerere de rulare (requested) sa poata fi potrivita cu jobul ei
SOURCE = "neo"

# multi asteroizi sunt observati abia dupa ce au trecut, iar datele se corecteaza ulterior
DAYS_BACK = 7
DAYS_AHEAD = 60


def run(session_factory: SessionFactory = SessionLocal, run_id: int | None = None) -> int:
    # returneaza id-ul rularii; la orice eroare o marcheaza "failed" si o re-ridica
    # run_id = o rulare deja preluata de worker; altfel se creeaza una noua
    if run_id is None:
        run_id = start_run(SOURCE, session_factory)
    try:
        today = utc_today()
        events = fetch_close_approaches(today - timedelta(days=DAYS_BACK), today + timedelta(days=DAYS_AHEAD))
        # sesiunea importului e separata de cele folosite pentru evidenta rularii
        with session_factory() as db:
            result = persist_neo_events(db, events)
        finish_run(run_id, len(events), result, session_factory)
    except Exception as error:
        logger.exception("NEO import failed (run %s)", run_id)
        fail_run(run_id, error, session_factory)
        raise
    return run_id
