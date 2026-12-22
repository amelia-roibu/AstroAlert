# jobul de import al ploilor de meteoriti: calculeaza maximele din setul de date
# IMO si le salveaza; nu foloseste reteaua si nu depinde de routere

import logging

from app.core.years import FIRST_SUPPORTED_YEAR, LAST_SUPPORTED_YEAR
from app.database.connection import SessionLocal
from app.services.ingestion_runs import SessionFactory, fail_run, finish_run, start_run
from app.services.meteor_dataset import load_meteor_dataset
from app.services.meteor_showers import generate_occurrences, to_meteor_shower_event
from app.services.persistence import persist_meteor_shower_events

logger = logging.getLogger(__name__)

# numele sursei din registry (app/jobs/registry.py)
SOURCE = "meteor-showers"


def run(session_factory: SessionFactory = SessionLocal,
        first_year: int = FIRST_SUPPORTED_YEAR,
        last_year: int = LAST_SUPPORTED_YEAR,
        run_id: int | None = None) -> int:
    # returneaza id-ul rularii; la orice eroare o marcheaza "failed" si o re-ridica
    # run_id = o rulare deja preluata de worker; altfel se creeaza una noua
    if run_id is None:
        run_id = start_run(SOURCE, session_factory)
    try:
        if not (FIRST_SUPPORTED_YEAR <= first_year <= last_year <= LAST_SUPPORTED_YEAR):
            raise ValueError(f"Invalid year range {first_year}-{last_year}; "
                             f"supported: {FIRST_SUPPORTED_YEAR}-{LAST_SUPPORTED_YEAR}")
        # tot ce se calculeaza se construieste inainte sa se deschida sesiunea de scriere
        dataset = load_meteor_dataset()
        events = [to_meteor_shower_event(occurrence, dataset.source.edition)
                  for occurrence in generate_occurrences(dataset.showers, first_year, last_year)]
        with session_factory() as db:
            result = persist_meteor_shower_events(db, events)
        finish_run(run_id, len(events), result, session_factory)
    except Exception as error:
        logger.exception("Meteor shower import failed (run %s)", run_id)
        fail_run(run_id, error, session_factory)
        raise
    return run_id
