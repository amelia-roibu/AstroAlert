from datetime import datetime
from enum import StrEnum

from sqlalchemy import DateTime, ForeignKey, Integer, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database.connection import Base


class NotificationStatus(StrEnum):
    # PENDING ramas dupa o oprire brusca sau o eroare a bazei imediat dupa trimitere:
    # nu se stie daca emailul a plecat, deci nu se retrimite
    PENDING = "pending"
    SENT = "sent"
    FAILED = "failed"


class Notification(Base):
    # un email catre un abonament, pentru un eveniment; randul se scrie inainte de trimitere
    __tablename__ = "notifications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    subscription_id: Mapped[int] = mapped_column(ForeignKey("subscriptions.id"))
    event_id: Mapped[int] = mapped_column(ForeignKey("astronomical_events.id"))
    status: Mapped[str] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    # acelasi email nu se trimite de doua ori
    __table_args__ = (UniqueConstraint("subscription_id", "event_id", name="uq_notification_subscription_event"),)
