from datetime import datetime
from enum import StrEnum

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database.connection import Base


class SubscriptionEventType(StrEnum):
    # ECLIPSE acopera ambele tipuri; eclipse_type alege doar una dintre ele
    NEO = "NEO"
    ECLIPSE = "ECLIPSE"
    METEOR_SHOWER = "METEOR_SHOWER"
    SOLAR_FLARE = "SOLAR_FLARE"
    CME = "CME"


class SubscriptionTrigger(StrEnum):
    ON_APPEARANCE = "on_appearance"
    REMINDER = "reminder"


class Subscription(Base):
    # o regula de alerta a unui utilizator; regulile fiecarui tip sunt in app/schemas/subscription.py
    __tablename__ = "subscriptions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    event_type: Mapped[str] = mapped_column(String(50))
    trigger: Mapped[str] = mapped_column(String(20))
    # doar pentru reminder
    remind_days_before: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    # criteriile; NULL = nesetat sau nepotrivit cu tipul
    hazardous_only: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    max_distance_km: Mapped[float | None] = mapped_column(Float, nullable=True)
    min_diameter_km: Mapped[float | None] = mapped_column(Float, nullable=True)
    eclipse_type: Mapped[str | None] = mapped_column(String(20), nullable=True)
    eclipse_subtype: Mapped[str | None] = mapped_column(String(30), nullable=True)
    visibility_region: Mapped[str | None] = mapped_column(String(100), nullable=True)
    min_magnitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    min_zhr: Mapped[int | None] = mapped_column(Integer, nullable=True)
    min_flare_class: Mapped[str | None] = mapped_column(String(10), nullable=True)
    min_cme_speed_km_s: Mapped[float | None] = mapped_column(Float, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())
