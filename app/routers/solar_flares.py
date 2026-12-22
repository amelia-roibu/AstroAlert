import logging
from datetime import date
from fastapi import APIRouter, Query, HTTPException, Depends
from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError
from app.core.dates import (DONKI_DEFAULT_WINDOW_DAYS, DONKI_FIRST_DATE, DONKI_LAST_DATE,
                            resolve_date_range)
from app.database.connection import get_db
from app.schemas.solar_flare import SolarFlareListResponse
from app.services.filtering import filter_solar_flare_events
from app.services.flare_classes import flare_flux
from app.services.persistence import get_solar_flare_events_from_db

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api",
                   tags=["Astronomical Events"])

@router.get("/solar-flares", response_model=SolarFlareListResponse)
def get_solar_flares(start_date: date | None = Query(default=None,
                                                     ge=DONKI_FIRST_DATE,
                                                     le=DONKI_LAST_DATE,
                                                     description="First day of the range (UTC date). "
                                                                 f"Allowed range: {DONKI_FIRST_DATE} to {DONKI_LAST_DATE}. "
                                                                 "If both dates are omitted, the range is the last "
                                                                 f"{DONKI_DEFAULT_WINDOW_DAYS} UTC days, including today. "
                                                                 f"If only end_date is given, start_date is {DONKI_DEFAULT_WINDOW_DAYS - 1} days earlier."),
                     end_date: date | None = Query(default=None,
                                                   ge=DONKI_FIRST_DATE,
                                                   le=DONKI_LAST_DATE,
                                                   description="Last day of the range, inclusive (UTC date). "
                                                               "Must not be before start_date. "
                                                               f"If only start_date is given, the range covers {DONKI_DEFAULT_WINDOW_DAYS} days. "
                                                               "The range is not limited to 60 days (only the import is)."),
                     min_class: str | None = Query(default=None,
                                                   description="Minimum flare class: a letter A, B, C, M or X with an "
                                                               "optional magnitude, for example M, M1.5 or X2. "
                                                               "Compared by X-ray flux, inclusive (M10 equals X1)."),
                     db: Session = Depends(get_db)):
    """Solar flares stored in the database (imported separately from NASA DONKI).

    Reads only from the database; the data is imported by
    `python -m app.jobs ingest solar-flares`. Flares are matched by the UTC date of their begin time.
    """
    if min_class is not None:
        try:
            flare_flux(min_class)
        except ValueError as error:
            raise HTTPException(status_code=422,
                                detail="min_class must be a flare class such as M, M1.5 or X2") from error

    try:
        start_date, end_date = resolve_date_range(start_date, end_date, DONKI_DEFAULT_WINDOW_DAYS)
    except ValueError as error:
        raise HTTPException(status_code=422,
                            detail="end_date must not be before start_date") from error

    # API-ul citeste doar din baza de date; datele sunt importate de jobul
    # `python -m app.jobs ingest solar-flares`
    try:
        events = get_solar_flare_events_from_db(db, start_date, end_date)

        total_events = len(events)

        events = filter_solar_flare_events(events, min_class)
    except SQLAlchemyError as error:
        logger.exception("Database error while retrieving solar flares")
        raise HTTPException(status_code=500,
                            detail="Could not retrieve solar flares") from error

    return SolarFlareListResponse(start_date=start_date,
                                  end_date=end_date,
                                  total_events=total_events,
                                  matched_events=len(events),
                                  events=events)
