# jobul de import al flare-urilor solare din NASA DONKI
# acelasi cod va fi apelat si de functia Azure; nu depinde de routere

import logging
from datetime import timedelta

from app.core.config import DONKI_LOOKBACK_DAYS
from app.core.dates import utc_today
from app.database.connection import SessionLocal
from app.services.ingestion_runs import SessionFactory, fail_run, finish_run, start_run
from app.services.nasa_donki import fetch_solar_flares
from app.services.nasa_errors import NasaConfigurationError
from app.services.persistence import persist_solar_flare_events

logger = logging.getLogger(__name__)

# numele sursei din registry (app/jobs/registry.py)
SOURCE = "solar-flares"
MAX_DAYS = 60


def run(session_factory: SessionFactory = SessionLocal,
        days: int = DONKI_LOOKBACK_DAYS,
        run_id: int | None = None) -> int:
    # returneaza id-ul rularii; la orice eroare o marcheaza "failed" si o re-ridica
    # run_id = o rulare deja preluata de worker; altfel se creeaza una noua
    if run_id is None:
        run_id = start_run(SOURCE, session_factory)
    try:
        # validarea e in try, ca rularea sa fie inregistrata ca esuata, fara cerere HTTP
        if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= MAX_DAYS:
            raise NasaConfigurationError(f"DONKI_LOOKBACK_DAYS must be an integer between 1 and {MAX_DAYS}.")

        end = utc_today()
        start = end - timedelta(days=days - 1)
        events = fetch_solar_flares(start, end)
        with session_factory() as db:
            result = persist_solar_flare_events(db, events)
        finish_run(run_id, len(events), result, session_factory)
    except Exception as error:
        logger.exception("Solar flare import failed (run %s)", run_id)
        fail_run(run_id, error, session_factory)
        raise
    return run_id
