from datetime import date, datetime, timezone
import logging
from fastapi import APIRouter, Query, HTTPException, Depends
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from app.core.config import NASA_API_KEY
from app.schemas.neo import NeoFeedResponse
from app.services.nasa import NEOWS_FIRST_DATE, NEOWS_LAST_DATE, fetch_neo_feed
from app.services.filtering import filter_neo_events
from app.services.persistence import persist_neo_events
from app.database.connection import get_db

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api",
                   tags=["Astronomical Events"])
# tagurile sunt folosite in principal pentru organizarea documentatiei interactive Swagger

def utc_today() -> date:
    # datele NASA NeoWs sunt pe zile UTC; date.today() ar folosi fusul orar al
    # serverului (ora Romaniei local, UTC pe Azure), deci "azi" ar diferi
    return datetime.now(timezone.utc).date()

@router.get("/neo", response_model=NeoFeedResponse)
# functie sincrona (def): FastAPI o ruleaza intr-un thread separat, asa ca
# serverul poate gestiona alte cereri cat timp asteptam raspunsul NASA
def get_nasa_neo(start_date: date = Query(default_factory=utc_today, # se transmite functia, apelata la fiecare cerere
                                          ge=NEOWS_FIRST_DATE,
                                          le=NEOWS_LAST_DATE,
                                          description="First day of the window (UTC date). NASA returns the close approaches "
                                                      "from this date and the following 7 days, 8 days in total. "
                                                      f"Allowed range: {NEOWS_FIRST_DATE} to {NEOWS_LAST_DATE}, the period "
                                                      "covered by NASA's close-approach data. Defaults to the current UTC date."),
                hazardous_only: bool = Query(default=False),
                max_distance_km: float | None = Query(default=None, gt=0),
                min_diameter_km: float | None = Query(default=None, gt=0,
                                                      description="Minimum diameter in km, compared with the upper bound of NASA's size estimate (estimated_diameter_max)."),
                min_velocity_km_h: float | None = Query(default=None, gt=0),
                db: Session = Depends(get_db),):
    # erorile NASA (NasaError) sunt transformate in raspunsuri HTTP in app/main.py
    events = fetch_neo_feed(start_date, NASA_API_KEY)

    try:
        persist_neo_events(db, events)

    except SQLAlchemyError as error:
        logger.exception("Database error while persisting NEO events")
        raise HTTPException (status_code=500,
                             detail="Could not save astronomical events",) from error

    filtered_events = filter_neo_events(events=events,
                                        hazardous_only=hazardous_only,
                                        max_distance_km=max_distance_km,
                                        min_diameter_km=min_diameter_km,
                                        min_velocity_km_h=min_velocity_km_h)

    return NeoFeedResponse(start_date=start_date,
                           total_events=len(events),
                           matched_events=len(filtered_events),
                           events=filtered_events)