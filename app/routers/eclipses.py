import logging
from fastapi import APIRouter, Query, HTTPException, Depends
from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError
from app.database.connection import get_db
from app.schemas.eclipse import EclipseListResponse
from app.services.nasa_eclipses import synchronize_eclipse_catalog
from app.services.persistence import get_eclipse_events_from_db
from app.services.filtering import filter_eclipse_events

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api",
                   tags=["Astronomical Events"])

def get_eclipses(db: Session,
                 eclipse_type: str,
                 year: int,
                 eclipse_subtype: str | None = None,
                 min_magnitude: float | None = None,
                 max_magnitude: float | None = None,
                 saros_number: int | None = None,
                 visibility_region: str | None = None) -> EclipseListResponse:
    # erorile NASA (NasaError) sunt transformate in raspunsuri HTTP in app/main.py
    try:
        synchronize_eclipse_catalog(db, eclipse_type, year)

        events = get_eclipse_events_from_db(db,eclipse_type,year)

        total_events = len(events)

        events = filter_eclipse_events(events=events,
                                       eclipse_subtype=eclipse_subtype,
                                       min_magnitude=min_magnitude,
                                       max_magnitude=max_magnitude,
                                       saros_number=saros_number,
                                       visibility_region=visibility_region)
    except SQLAlchemyError as error:
        logger.exception("Database error while retrieving eclipses")
        raise HTTPException(status_code=500,
                            detail="Could not retrieve eclipse events") from error

    return EclipseListResponse(start_year=year,
                               end_year=year,
                               total_events=total_events,
                               events=events)
@router.get("/eclipses/solar", response_model=EclipseListResponse)
def get_solar_eclipses(year: int = Query(..., ge=2020, le=2050),
                      eclipse_subtype: str | None = Query(default=None),
                      min_magnitude: float | None = Query(default=None),
                      max_magnitude: float | None = Query(default=None),
                      saros_number: int | None = Query(default=None, ge=1),
                      visibility_region: str | None = Query(default=None),
                      db: Session = Depends(get_db)):
    return get_eclipses(db, "solar", year,
                        eclipse_subtype, min_magnitude, max_magnitude,
                        saros_number, visibility_region)

@router.get("/eclipses/lunar", response_model=EclipseListResponse)
def get_lunar_eclipses(year: int = Query(..., ge=2020, le=2050),
                       eclipse_subtype: str | None = Query(default=None),
                       min_magnitude: float | None = Query(default=None),
                       max_magnitude: float | None = Query(default=None),
                       saros_number: int | None = Query(default=None, ge=1),
                       visibility_region: str | None = Query(default=None),
                       db: Session = Depends(get_db)):
    return get_eclipses(db,"lunar", year,
                        eclipse_subtype, min_magnitude, max_magnitude,
                        saros_number, visibility_region)