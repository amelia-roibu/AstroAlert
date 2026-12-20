import logging
from fastapi import APIRouter, Query, HTTPException, Depends
from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError
from app.core.years import FIRST_SUPPORTED_YEAR, LAST_SUPPORTED_YEAR
from app.database.connection import get_db
from app.schemas.meteor_shower import MeteorShowerListResponse
from app.services.persistence import get_meteor_shower_events_from_db
from app.services.filtering import filter_meteor_shower_events

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api",
                   tags=["Astronomical Events"])

@router.get("/meteor-showers", response_model=MeteorShowerListResponse)
def get_meteor_showers(year: int = Query(..., ge=FIRST_SUPPORTED_YEAR, le=LAST_SUPPORTED_YEAR),
                       min_zhr: int | None = Query(default=None, ge=0,
                                                   description="Minimum typical ZHR at maximum (IMO), inclusive"),
                       db: Session = Depends(get_db)):
    """Meteor showers whose maximum falls in the given year.

    Maxima are nominal predictions, computed from the IMO solar longitudes.
    """
    # API-ul citeste doar din baza de date; datele sunt importate de jobul
    # `python -m app.jobs ingest meteor-showers`
    try:
        events = get_meteor_shower_events_from_db(db, year)

        total_events = len(events)

        events = filter_meteor_shower_events(events, min_zhr)
    except SQLAlchemyError as error:
        logger.exception("Database error while retrieving meteor showers")
        raise HTTPException(status_code=500,
                            detail="Could not retrieve meteor shower events") from error

    return MeteorShowerListResponse(year=year,
                                    total_events=total_events,
                                    matched_events=len(events),
                                    events=events)
