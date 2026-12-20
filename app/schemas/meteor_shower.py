from datetime import date, datetime
from pydantic import BaseModel, Field
from app.schemas.common import AstronomicalEventBase


class MeteorShowerEvent(AstronomicalEventBase):
    shower_code: str = Field(description="Three-letter IAU shower code")
    iau_number: int
    peak_at: datetime = Field(description="Nominal predicted maximum (UTC), calculated from the IMO solar longitude")
    peak_solar_longitude_deg: float = Field(description="Solar longitude of the maximum (J2000), degrees")
    activity_start: date
    activity_end: date
    zhr: int = Field(description="Typical zenithal hourly rate at maximum (IMO)")
    radiant_ra_deg: float
    radiant_dec_deg: float
    velocity_km_s: float
    dataset_edition: str = Field(description="Edition of the IMO calendar the data comes from")


# raspunsul endpointului care va returna ploile de meteoriti dintr-un an
class MeteorShowerListResponse(BaseModel):
    year: int
    total_events: int = Field(description="Number of meteor showers in the requested year, before filters")
    matched_events: int = Field(description="Number of meteor showers that match the filters (the length of events)")
    events: list[MeteorShowerEvent]
