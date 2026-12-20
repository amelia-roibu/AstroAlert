from datetime import date, timedelta
import logging
from fastapi import APIRouter, Query, HTTPException, Depends
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from app.core.dates import NEO_DEFAULT_WINDOW_DAYS, NEO_FIRST_DATE, NEO_LAST_DATE, utc_today
from app.schemas.neo import NeoFeedResponse
from app.services.filtering import filter_neo_events
from app.services.persistence import get_neo_events_from_db
from app.database.connection import get_db

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api",
                   tags=["Astronomical Events"])
# tagurile sunt folosite in principal pentru organizarea documentatiei interactive Swagger

@router.get("/neo", response_model=NeoFeedResponse)
# functie sincrona (def): FastAPI o ruleaza intr-un thread separat
def get_nasa_neo(start_date: date = Query(default_factory=utc_today, # se transmite functia, apelata la fiecare cerere
                                     ge=NEO_FIRST_DATE,
                                     le=NEO_LAST_DATE,
                                     description="First day of the window (UTC date). "
                                                 f"Allowed range: {NEO_FIRST_DATE} to {NEO_LAST_DATE}. "
                                                 "Defaults to the current UTC date."),
            end_date: date | None = Query(default=None,
                                          ge=NEO_FIRST_DATE,
                                          le=NEO_LAST_DATE,
                                          description="Last day of the window, inclusive (UTC date). "
                                                      "Must not be before start_date. "
                                                      "Defaults to start_date plus 7 days (8 days in total)."),
            hazardous_only: bool = Query(default=False),
            max_distance_km: float | None = Query(default=None, gt=0),
            min_diameter_km: float | None = Query(default=None, gt=0,
                                                  description="Minimum diameter in km, compared with the upper bound of NASA's size estimate (estimated_diameter_max)."),
            min_velocity_km_h: float | None = Query(default=None, gt=0),
            db: Session = Depends(get_db),):
    """Close approaches of near-Earth objects stored in the database (imported separately from NASA NeoWs)."""
    if end_date is None:
        end_date = start_date + timedelta(days=NEO_DEFAULT_WINDOW_DAYS)

    if end_date < start_date:
        raise HTTPException(status_code=422,
                            detail="end_date must not be before start_date")

    try:
        events = get_neo_events_from_db(db, start_date, end_date)

    except SQLAlchemyError as error:
        logger.exception("Database error while retrieving NEO events")
        raise HTTPException(status_code=500,
                            detail="Could not retrieve astronomical events",) from error

    filtered_events = filter_neo_events(events=events,
                                        hazardous_only=hazardous_only,
                                        max_distance_km=max_distance_km,
                                        min_diameter_km=min_diameter_km,
                                        min_velocity_km_h=min_velocity_km_h)

    return NeoFeedResponse(start_date=start_date,
                           end_date=end_date,
                           total_events=len(events),
                           matched_events=len(filtered_events),
                           events=filtered_events)
