# abonamentele utilizatorilor; proprietarul (user_id) vine mereu din token

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime

from sqlalchemy import delete, func, select, true, update
from sqlalchemy.orm import Session

from app.models import Notification, Subscription, User
from app.models.subscription import SubscriptionEventType
from app.schemas.subscription import SubscriptionCreate, SubscriptionUpdate, subscription_rules

MAX_ACTIVE_SUBSCRIPTIONS = 20


class SubscriptionNotFoundError(Exception):
    """The subscription does not exist or belongs to another user."""


class SubscriptionLimitError(Exception):
    """The user already has the maximum number of active subscriptions."""


@contextmanager
def _user_locked(db: Session, user_id: int) -> Iterator[None]:
    # scrierile aceluiasi utilizator se executa pe rand, chiar si din procese diferite:
    # UPDATE-ul ia blocajul de scriere inainte de orice citire, iar a doua cerere asteapta
    # commit-ul primei si abia apoi numara. SELECT FOR UPDATE nu are efect in SQLite
    # rollback: incheie tranzactia deschisa la incarcarea utilizatorului
    db.rollback()
    try:
        # updated_at primeste valoarea lui, altfel onupdate ar schimba-o
        db.execute(update(User).where(User.id == user_id).values(updated_at=User.updated_at),
                   execution_options={"synchronize_session": False})
        yield
        db.commit()
    except BaseException:
        db.rollback()
        raise


def _find(db: Session, user_id: int, subscription_id: int) -> Subscription:
    subscription = db.scalars(select(Subscription).where(Subscription.id == subscription_id,
                                                         Subscription.user_id == user_id)).first()
    if subscription is None:
        raise SubscriptionNotFoundError
    return subscription


def _require_free_place(db: Session, user_id: int) -> None:
    # se apeleaza doar in _user_locked, inainte de o creare sau o reactivare
    active = db.scalar(select(func.count()).select_from(Subscription)
                       .where(Subscription.user_id == user_id, Subscription.is_active == true()))
    if active >= MAX_ACTIVE_SUBSCRIPTIONS:
        raise SubscriptionLimitError


def _save(db: Session, subscription: Subscription) -> None:
    # recitit si detasat inainte de commit: raspunsul arata exact ce s-a salvat aici, iar dupa
    # commit nu mai urmeaza o citire care ar putea esua desi salvarea a reusit
    db.flush()
    db.refresh(subscription)
    db.expunge(subscription)


def create_subscription(db: Session, user_id: int, data: SubscriptionCreate) -> Subscription:
    with _user_locked(db, user_id):
        _require_free_place(db, user_id)
        subscription = Subscription(user_id=user_id, is_active=True, **data.model_dump(mode="json"))
        db.add(subscription)
        _save(db, subscription)
    return subscription


def update_subscription(db: Session, user_id: int, subscription_id: int, data: SubscriptionUpdate) -> Subscription:
    # ridica pydantic.ValidationError daca rezultatul combinat nu respecta regulile tipului
    sent = data.model_dump(exclude_unset=True)
    with _user_locked(db, user_id):
        subscription = _find(db, user_id, subscription_id)
        is_active = sent.pop("is_active", subscription.is_active)

        # valorile salvate, fara cele nesetate, peste care vin cele trimise (inclusiv null)
        names = {"event_type", "trigger", *SubscriptionUpdate.model_fields} - {"is_active"}
        stored = {name: getattr(subscription, name) for name in names}
        merged = {name: value for name, value in stored.items() if value is not None} | sent
        result = subscription_rules.validate_python(merged).model_dump(mode="json")

        if is_active and not subscription.is_active:
            _require_free_place(db, user_id)
        subscription.is_active = is_active
        for name, value in result.items():
            setattr(subscription, name, value)
        _save(db, subscription)
    return subscription


def delete_subscription(db: Session, user_id: int, subscription_id: int) -> None:
    with _user_locked(db, user_id):
        subscription = _find(db, user_id, subscription_id)
        # istoricul dispare odata cu abonamentul: SQLite poate refolosi id-ul, iar notificarile
        # vechi ar opri emailurile abonamentului nou
        db.execute(delete(Notification).where(Notification.subscription_id == subscription.id))
        db.delete(subscription)


def deactivate_from_email(db: Session, subscription_id: int, created_at: datetime) -> None:
    # linkul din email; fara efect daca abonamentul este deja inactiv, a fost sters sau id-ul lui
    # apartine acum altui abonament (created_at diferit)
    user_id = db.scalar(select(Subscription.user_id).where(Subscription.id == subscription_id))
    if user_id is None:
        return
    with _user_locked(db, user_id):
        try:
            subscription = _find(db, user_id, subscription_id)
        except SubscriptionNotFoundError:
            return
        # comparat in Python: SQLite pastreaza momentul ca text, cu sau fara microsecunde
        if subscription.created_at == created_at:
            subscription.is_active = False


def get_subscription(db: Session, user_id: int, subscription_id: int) -> Subscription:
    return _find(db, user_id, subscription_id)


def list_subscriptions(db: Session, user_id: int | None, event_type: SubscriptionEventType | None,
                       is_active: bool | None, limit: int, offset: int) -> tuple[int, list[Subscription]]:
    # returneaza (cate respecta filtrele, pagina ceruta); user_id None = toti utilizatorii (doar Admin)
    filters = []
    if user_id is not None:
        filters.append(Subscription.user_id == user_id)
    if event_type is not None:
        filters.append(Subscription.event_type == event_type.value)
    if is_active is not None:
        filters.append(Subscription.is_active == is_active)
    total = db.scalar(select(func.count()).select_from(Subscription).where(*filters))
    subscriptions = db.scalars(select(Subscription).where(*filters)
                               .order_by(Subscription.id.desc())
                               .limit(limit).offset(offset))
    return total, list(subscriptions)
