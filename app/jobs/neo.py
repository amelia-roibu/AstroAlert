# jobul de import NEO: descarca fereastra de 8 zile de la NASA NeoWs si o salveaza
# acelasi cod va fi apelat si de functia Azure; nu depinde de routere

import logging
from datetime import date

from app.core.config import NASA_API_KEY
from app.core.dates import utc_today
from app.database.connection import SessionLocal
from app.services.ingestion_runs import SessionFactory, fail_run, finish_run, start_run
from app.services.nasa import fetch_neo_feed
from app.services.persistence import persist_neo_events

logger = logging.getLogger(__name__)

# numele sursei din registry (app/jobs/registry.py); apare in ingestion_runs.source,
# ca o cerere de rulare (requested) sa poata fi potrivita cu jobul ei
SOURCE = "neo"


def run(session_factory: SessionFactory = SessionLocal,
        start_date: date | None = None,
        api_key: str | None = NASA_API_KEY,
        run_id: int | None = None) -> int:
    # returneaza id-ul rularii; la orice eroare o marcheaza "failed" si o re-ridica
    # run_id = o rulare deja preluata de worker; altfel se creeaza una noua
    if run_id is None:
        run_id = start_run(SOURCE, session_factory)
    try:
        events = fetch_neo_feed(start_date or utc_today(), api_key)
        # sesiunea importului e separata de cele folosite pentru evidenta rularii
        with session_factory() as db:
            result = persist_neo_events(db, events)
        finish_run(run_id, len(events), result, session_factory)
    except Exception as error:
        logger.exception("NEO import failed (run %s)", run_id)
        fail_run(run_id, error, session_factory)
        raise
    return run_id
