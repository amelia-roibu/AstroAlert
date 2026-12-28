from datetime import date, datetime

from pydantic import BaseModel, Field

from app.models.notification import NotificationStatus


class NotificationEvent(BaseModel):
    event_type: str = Field(description="NEO, SOLAR_ECLIPSE, LUNAR_ECLIPSE, METEOR_SHOWER, SOLAR_FLARE or CME")
    name: str
    event_date: date


class NotificationResponse(BaseModel):
    id: int
    subscription_id: int
    status: NotificationStatus = Field(description="sent: the email was sent. failed: the email was not sent and will "
                                                   "not be retried. pending: the result was not recorded, so the "
                                                   "email may or may not have been sent")
    created_at: datetime = Field(description="UTC")
    sent_at: datetime | None = Field(description="UTC; null unless the status is sent")
    event: NotificationEvent = Field(description="The event with its current name and date")


class NotificationListResponse(BaseModel):
    total_notifications: int = Field(description="All notifications of the user, before paging")
    limit: int
    offset: int
    notifications: list[NotificationResponse] = Field(description="Newest first")
