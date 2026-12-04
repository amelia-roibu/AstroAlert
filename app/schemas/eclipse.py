from datetime import time
from typing import Literal
from pydantic import BaseModel, Field
from app.schemas.common import AstronomicalEventBase

# tipurile de eclipsa care apar in cataloagele NASA (verificate pentru 2011-2050)
SolarEclipseSubtype = Literal["total", "annular", "hybrid", "partial"]
LunarEclipseSubtype = Literal["total", "partial", "penumbral"]

class EclipseEvent(AstronomicalEventBase):
    eclipse_type: Literal["solar", "lunar"]
    eclipse_subtype: str
    greatest_eclipse_td: time | None = None
    magnitude: float | None = None
    saros_number: int | None = None
    duration: str | None = None
    visibility_regions: str | None = None

# raspunsul endpointului care va returna lista de eclipse in parametri
class EclipseListResponse(BaseModel):
    year: int
    total_events: int = Field(description="Number of eclipses of this type in the requested year, before filters")
    matched_events: int = Field(description="Number of eclipses that match the filters (the length of events)")
    events: list[EclipseEvent]