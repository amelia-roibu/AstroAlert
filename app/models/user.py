from datetime import datetime

from sqlalchemy import DateTime, Integer, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database.connection import Base


class User(Base):
    # utilizatorul autentificat, creat la prima cerere cu un token valid
    # rolurile nu se salveaza: se citesc din token la fiecare cerere
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # claim-ul oid, singurul identificator al utilizatorului
    entra_object_id: Mapped[str] = mapped_column(String(36))
    # doar data de contact: poate lipsi, nu e unica si nu dovedeste identitatea
    email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())

    __table_args__ = (UniqueConstraint("entra_object_id", name="uq_users_entra_object_id"),)
