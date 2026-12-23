from sqlalchemy.orm import Session

from app.models import User
from app.services.persistence import retry_on_conflict


def get_or_create_user(db: Session, entra_object_id: str, email: str | None) -> User:
    # doua prime cereri simultane pot insera acelasi utilizator; a doua il
    # gaseste la reincercare
    return retry_on_conflict(db, lambda: _get_or_create_user_once(db, entra_object_id, email))

def _get_or_create_user_once(db: Session, entra_object_id: str, email: str | None) -> User:
    user = db.query(User).filter_by(entra_object_id=entra_object_id).first()

    if user is None:
        user = User(entra_object_id=entra_object_id, email=email)
        db.add(user)
        db.commit()
    elif email is not None and user.email != email:
        # un token fara email nu sterge adresa salvata
        user.email = email
        db.commit()

    return user
