from pydantic import BaseModel, Field

from app.models.subscription import SubscriptionEventType
from app.schemas.cme import CmeEvent
from app.schemas.eclipse import EclipseEvent
from app.schemas.meteor_shower import MeteorShowerEvent
from app.schemas.neo import NeoEvent
from app.schemas.solar_flare import SolarFlareEvent


class MatchingEventsResponse(BaseModel):
    event_type: SubscriptionEventType = Field(description="The type of the subscription; all events have this type")
    total_events: int = Field(description="Upcoming events that match the subscription, before paging")
    limit: int
    offset: int
    events: list[NeoEvent] | list[EclipseEvent] | list[MeteorShowerEvent] | list[SolarFlareEvent] | list[CmeEvent] = (
        Field(description="By event date, then in the order they were stored; same fields as in the public event lists"))
