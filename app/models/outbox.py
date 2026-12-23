from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database.connection import Base


class OutboxMessage(Base):
    # mesajul pentru un eveniment nou, scris in aceeasi tranzactie cu evenimentul
    # doar pentru sursele cu notificari la aparitie (NEO si DONKI); eclipsele si
    # ploile de meteoriti vor folosi reamintiri
    __tablename__ = "outbox"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("astronomical_events.id"))
    event_type: Mapped[str] = mapped_column(String(50))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    # NULL = mesaj neprocesat
    processed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    # cel mult un mesaj pentru un eveniment
    __table_args__ = (UniqueConstraint("event_id", name="uq_outbox_event_id"),)
