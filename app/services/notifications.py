# notificarile la aparitie: citeste mesajele din outbox si trimite cate un email fiecarui abonat
# in Azure, mesajele vor veni din Service Bus; procesarea unui mesaj ramane aceeasi

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select, true, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.mail.sender import EmailSender, OutgoingEmail
from app.mail.templates import cme_alert, neo_alert, solar_flare_alert
from app.models import Notification, OutboxMessage, Subscription, User
from app.models.notification import NotificationStatus
from app.models.subscription import SubscriptionTrigger
from app.schemas.cme import CmeEvent
from app.schemas.neo import NeoEvent
from app.schemas.solar_flare import SolarFlareEvent
from app.services.ingestion_runs import SessionFactory, utc_now
from app.services.matching import find_matching_subscriptions
from app.services.persistence import (EventDetailsMissingError, EventNotFoundError, StoredEvent,
                                      UnknownEventTypeError, get_event_from_db)
from app.services.unsubscribe import check_unsubscribe_configuration, unsubscribe_link

logger = logging.getLogger(__name__)

# exploziile solare si CME mai vechi nu mai sunt o noutate (de ex. dupa o pauza a worker-ului)
MAX_SPACE_WEATHER_AGE = timedelta(hours=72)
# cat asteptam simularea unui CME, ca emailul sa contina efectul estimat asupra Pamantului
MAX_CME_WAIT = timedelta(hours=24)
WITHOUT_SIMULATION = {"not_modeled", "incomplete"}

TEMPLATES = {NeoEvent: neo_alert, SolarFlareEvent: solar_flare_alert, CmeEvent: cme_alert}


@dataclass
class SendResult:
    sent: int = 0
    failed: int = 0


@dataclass
class OutboxResult(SendResult):
    # mesaje prea vechi, inchise fara email
    expired: int = 0


def is_expired(event: StoredEvent, now: datetime) -> bool:
    if isinstance(event, NeoEvent):
        # se stie doar ziua apropierii, deci cea de azi nu a trecut
        return event.event_date < now.date()
    start = event.start_time if isinstance(event, CmeEvent) else event.begin_time
    return now - start > MAX_SPACE_WEATHER_AGE


def is_waiting_for_simulation(event: StoredEvent, now: datetime) -> bool:
    return (isinstance(event, CmeEvent) and event.earth_impact in WITHOUT_SIMULATION
            and now - event.start_time < MAX_CME_WAIT)


def process_outbox(session_factory: SessionFactory, sender: EmailSender,
                   should_stop: Callable[[], bool] = lambda: False) -> OutboxResult:
    result = OutboxResult()
    with session_factory() as db:
        message_ids = db.scalars(select(OutboxMessage.id).where(OutboxMessage.processed_at.is_(None))
                                 .order_by(OutboxMessage.id)).all()
    if not message_ids:
        return result
    # verificari facute inainte de orice modificare: o configurare gresita ar marca toate emailurile ca esuate, iar ele nu se reincearca
    check_unsubscribe_configuration()
    sender.check()
    try:
        for message_id in message_ids:
            if should_stop():
                break
            try:
                with session_factory() as db:
                    _process_message(db, message_id, sender, result)
            except SQLAlchemyError:
                # baza nu raspunde: nici mesajele urmatoare nu ar merge
                raise
            except Exception:
                # mesajul ramane neprocesat, dar nu le blocheaza pe celelalte
                logger.exception("Outbox message %s could not be processed", message_id)
    finally:
        if result != OutboxResult():
            logger.info("Notifications: %s sent, %s failed; %s old messages closed without an email",
                        result.sent, result.failed, result.expired)
    return result


def _process_message(db: Session, message_id: int, sender: EmailSender, result: OutboxResult) -> None:
    message = db.get_one(OutboxMessage, message_id)
    if message.processed_at is not None:
        # inchis intre timp de alt worker
        return
    event_id, appeared_at = message.event_id, message.created_at
    try:
        event = get_event_from_db(db, event_id)
        if type(event) not in TEMPLATES:
            raise UnknownEventTypeError(f"Event {event_id} has no on-appearance email")
    except (EventNotFoundError, EventDetailsMissingError, UnknownEventTypeError) as error:
        # nu se poate repara la o noua incercare; altfel ar esua la fiecare verificare
        logger.error("Outbox message %s closed without an email: %s", message_id, error)
        _close(db, message_id)
        return

    now = utc_now()
    if is_expired(event, now):
        if _close(db, message_id):
            result.expired += 1
        return
    if is_waiting_for_simulation(event, now):
        return

    recipients = [(subscription.id, subscription.user_id)
                  for subscription in find_matching_subscriptions(db, event_id)
                  if subscription.trigger == SubscriptionTrigger.ON_APPEARANCE]
    for subscription_id, user_id in recipients:
        # recitit inainte de fiecare email: abonamentul poate fi dezactivat sau sters intre timp,
        # iar SQLite poate da id-ul lui altui utilizator
        # doar abonamentele create inaintea evenimentului: evenimentele deja existente la abonare se afiseaza, fara email
        recipient = db.execute(select(User.email, Subscription.created_at).join(Subscription, Subscription.user_id == User.id)
                               .where(Subscription.id == subscription_id, User.id == user_id,
                                      Subscription.is_active == true(),
                                      Subscription.created_at < appeared_at)).one_or_none()
        if recipient is not None:
            notify(db, subscription_id, recipient.created_at, event_id, recipient.email, event,
                   TEMPLATES[type(event)], sender, result)
    # abia dupa toti abonatii: la o oprire brusca, mesajul se reia, iar cei deja notificati sunt sariti
    _close(db, message_id)


def _close(db: Session, message_id: int) -> bool:
    # doi workeri pot parcurge acelasi mesaj, dar numai unul il inchide
    closed = db.execute(update(OutboxMessage)
                        .where(OutboxMessage.id == message_id, OutboxMessage.processed_at.is_(None))
                        .values(processed_at=utc_now()))
    db.commit()
    return closed.rowcount == 1


def notify(db: Session, subscription_id: int, subscribed_at: datetime, event_id: int, email: str | None,
           event: StoredEvent, template: Callable[..., OutgoingEmail], sender: EmailSender, result: SendResult) -> None:
    # comuna cu reamintirile (reminders.py): cel mult un email pentru un abonament si un eveniment
    notification = Notification(subscription_id=subscription_id, event_id=event_id,
                                status=NotificationStatus.PENDING.value)
    db.add(notification)
    try:
        db.flush()
        notification_id = notification.id
        # salvat inainte de trimitere: un mesaj livrat de doua ori nu trimite al doilea email
        db.commit()
    except IntegrityError:
        # deja notificat sau abonament sters intre timp
        db.rollback()
        return

    status, sent_at = NotificationStatus.SENT, None
    try:
        sender.send(template(email, event, unsubscribe_link(subscription_id, subscribed_at)))
        sent_at = utc_now()
    except Exception as error:
        # un email esuat nu le opreste pe celelalte; doar tipul erorii, fara adresa sau continut
        logger.error("Notification %s failed: %s", notification_id, type(error).__name__)
        status = NotificationStatus.FAILED
    db.execute(update(Notification).where(Notification.id == notification_id)
               .values(status=status.value, sent_at=sent_at))
    db.commit()
    if status == NotificationStatus.SENT:
        result.sent += 1
    else:
        result.failed += 1
