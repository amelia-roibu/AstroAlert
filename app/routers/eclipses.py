import logging
from typing import Annotated
from fastapi import APIRouter, Query, HTTPException, Depends
from pydantic import BeforeValidator
from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError
from app.core.years import FIRST_SUPPORTED_YEAR, LAST_SUPPORTED_YEAR
from app.database.connection import get_db
from app.schemas.eclipse import EclipseListResponse, LunarEclipseSubtype, SolarEclipseSubtype
from app.services.persistence import get_eclipse_events_from_db
from app.services.filtering import filter_eclipse_events

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api",
                   tags=["Astronomical Events"])

def lowercase(value):
    # acceptam si "Total" sau "TOTAL", ca inainte de validarea stricta
    return value.lower() if isinstance(value, str) else value

# tipul de eclipsa este validat: o valoare necunoscuta da 422, nu o lista goala
SolarSubtypeQuery = Annotated[SolarEclipseSubtype | None, BeforeValidator(lowercase), Query()]
LunarSubtypeQuery = Annotated[LunarEclipseSubtype | None, BeforeValidator(lowercase), Query()]

def get_eclipses(db: Session,
                 eclipse_type: str,
                 year: int,
                 eclipse_subtype: str | None = None,
                 min_magnitude: float | None = None,
                 max_magnitude: float | None = None,
                 saros_number: int | None = None,
                 visibility_region: str | None = None) -> EclipseListResponse:
    # validam intervalul inainte de a interoga baza de date
    if min_magnitude is not None and max_magnitude is not None and min_magnitude > max_magnitude:
        raise HTTPException(status_code=422,
                            detail="min_magnitude must be less than or equal to max_magnitude")

    # API-ul citeste doar din baza de date; cataloagele sunt importate de jobul
    # `python -m app.jobs ingest eclipses`, nu la cerere
    try:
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

    return EclipseListResponse(year=year,
                               total_events=total_events,
                               matched_events=len(events),
                               events=events)

@router.get("/eclipses/solar", response_model=EclipseListResponse)
def get_solar_eclipses(year: int = Query(..., ge=FIRST_SUPPORTED_YEAR, le=LAST_SUPPORTED_YEAR),
                      eclipse_subtype: SolarSubtypeQuery = None,
                      min_magnitude: float | None = Query(default=None),
                      max_magnitude: float | None = Query(default=None),
                      saros_number: int | None = Query(default=None, ge=1),
                      visibility_region: str | None = Query(default=None),
                      db: Session = Depends(get_db)):
    return get_eclipses(db, "solar", year,
                        eclipse_subtype, min_magnitude, max_magnitude,
                        saros_number, visibility_region)

@router.get("/eclipses/lunar", response_model=EclipseListResponse)
def get_lunar_eclipses(year: int = Query(..., ge=FIRST_SUPPORTED_YEAR, le=LAST_SUPPORTED_YEAR),
                       eclipse_subtype: LunarSubtypeQuery = None,
                       min_magnitude: float | None = Query(default=None),
                       max_magnitude: float | None = Query(default=None),
                       saros_number: int | None = Query(default=None, ge=1),
                       visibility_region: str | None = Query(default=None),
                       db: Session = Depends(get_db)):
    return get_eclipses(db,"lunar", year,
                        eclipse_subtype, min_magnitude, max_magnitude,
                        saros_number, visibility_region)