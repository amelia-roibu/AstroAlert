# aici avem data models

from datetime import date
from pydantic import BaseModel, Field
from app.schemas.common import AstronomicalEventBase


# definim 2 modele Pydantic
class NeoEvent(AstronomicalEventBase):
    external_id: str
    close_approach_date: date
    is_potentially_hazardous: bool
    # NASA da un interval estimat (min - max); pastram limita superioara, deci
    # filtrele pe diametru sunt conservatoare (nu ratam un asteroid posibil mare)
    estimated_diameter_km: float = Field(description="Upper bound of NASA's estimated diameter (estimated_diameter_max), in km")
    miss_distance_km: float # in km
    relative_velocity_km_h: float # in km/h
    orbiting_body: str
    # o valoare numerica fara unitate poate produce confuzii si erori de interpretare

# raspunsul complet al endpointului
class NeoFeedResponse(BaseModel):
    start_date: date
    end_date: date
    total_events: int = Field(description="Number of close approaches stored in the database for the requested window, before filters")
    matched_events: int = Field(description="Number of close approaches that match the filters (the length of events)")
    events: list[NeoEvent]