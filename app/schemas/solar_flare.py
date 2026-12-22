from datetime import datetime
from pydantic import Field
from app.schemas.common import AstronomicalEventBase


class SolarFlareEvent(AstronomicalEventBase):
    class_type: str = Field(description="Flare class as reported by DONKI, for example X8.7")
    class_letter: str = Field(description="Class letter (A, B, C, M or X)")
    class_magnitude: float = Field(description="Numeric part of the class, for example 8.7")
    begin_time: datetime = Field(description="Start of the flare (UTC)")
    peak_time: datetime = Field(description="Peak of the flare (UTC)")
    end_time: datetime | None = Field(default=None, description="End of the flare (UTC), if known")
    active_region: int | None = Field(default=None, description="NOAA active region number, if known")
