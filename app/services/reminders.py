# reamintirile: cu remind_days_before zile inaintea eclipselor si a ploilor de meteoriti
# foloseste aceeasi tabela notifications ca notificarile la aparitie, deci o rulare repetata nu retrimite nimic

import logging
from collections.abc import Callable
from datetime import date, datetime, time, timedelta

from sqlalchemy import select, true
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.mail.sender import EmailSender, OutgoingEmail
from app.mail.templates import lunar_eclipse_reminder, meteor_shower_reminder, solar_eclipse_reminder
from app.models import AstronomicalEvent, Subscription, User
from app.models.subscription import SubscriptionTrigger
from app.schemas.eclipse import EclipseEvent
from app.schemas.meteor_shower import MeteorShowerEvent
from app.services.ingestion_runs import SessionFactory
from app.services.matching import find_matching_subscriptions
from app.services.notifications import SendResult, notify
from app.services.persistence import get_event_from_db
from app.services.unsubscribe import check_unsubscribe_configuration

logger = logging.getLogger(__name__)

EVENT_TYPES = ("SOLAR_ECLIPSE", "LUNAR_ECLIPSE", "METEOR_SHOWER")


def reminder_email(recipient: str, event: EclipseEvent | MeteorShowerEvent, unsubscribe_url: str) -> OutgoingEmail:
    if isinstance(event, MeteorShowerEvent):
        template = meteor_shower_reminder
    else:
        template = solar_eclipse_reminder if event.eclipse_type == "solar" else lunar_eclipse_reminder
    return template(recipient, event, unsubscribe_url)


def send_reminders(session_factory: SessionFactory, sender: EmailSender, today: date,
                   should_stop: Callable[[], bool] = lambda: False) -> SendResult:
    # today = ziua UTC; se numara zile calendaristice pana la data canonica a evenimentului (start_date)
    # pentru eclipse ea este data TD, cu aproximativ un minut inaintea UTC
    result = SendResult()
    with session_factory() as db:
        events = _due_events(db, today)
    if not events:
        return result
    # inainte de orice modificare: un email esuat nu se reincearca
    check_unsubscribe_configuration()
    sender.check()
    try:
        for event_id, days_before in events:
            if should_stop():
                break
            try:
                with session_factory() as db:
                    _remind(db, event_id, days_before, sender, result)
            except SQLAlchemyError:
                # baza nu raspunde: worker-ul reia toata verificarea
                raise
            except Exception:
                # de ex. un eveniment fara detalii; nu le blocheaza pe celelalte
                logger.exception("The reminders for event %s could not be sent", event_id)
    finally:
        if result != SendResult():
            logger.info("Reminders: %s sent, %s failed", result.sent, result.failed)
    return result


def _due_events(db: Session, today: date) -> list[tuple[int, int]]:
    # (id-ul evenimentului, cate zile mai sunt), doar pentru intervalele cerute de un abonament activ
    intervals = db.scalars(select(Subscription.remind_days_before).distinct()
                           .where(Subscription.trigger == SubscriptionTrigger.REMINDER.value,
                                  Subscription.is_active == true(),
                                  Subscription.remind_days_before.is_not(None)))
    # start_date este mereu la ora 00:00
    days = {datetime.combine(today + timedelta(days=interval), time.min): interval for interval in intervals}
    events = db.execute(select(AstronomicalEvent.id, AstronomicalEvent.start_date)
                        .where(AstronomicalEvent.event_type.in_(EVENT_TYPES),
                               AstronomicalEvent.start_date.in_(days))
                        .order_by(AstronomicalEvent.start_date, AstronomicalEvent.id))
    return [(event_id, days[start_date]) for event_id, start_date in events]


def _remind(db: Session, event_id: int, days_before: int, sender: EmailSender, result: SendResult) -> None:
    event = get_event_from_db(db, event_id)
    recipients = [(subscription.id, subscription.user_id)
                  for subscription in find_matching_subscriptions(db, event_id)
                  if subscription.trigger == SubscriptionTrigger.REMINDER]
    for subscription_id, user_id in recipients:
        # doar abonamentele cu acest interval; recitit inainte de fiecare email, ca in notifications.py,
        # pentru ca abonamentul se poate schimba intre timp
        recipient = db.execute(select(User.email, Subscription.created_at).join(Subscription, Subscription.user_id == User.id)
                               .where(Subscription.id == subscription_id, User.id == user_id,
                                      Subscription.is_active == true(),
                                      Subscription.remind_days_before == days_before)).one_or_none()
        if recipient is not None:
            notify(db, subscription_id, recipient.created_at, event_id, recipient.email, event,
                   reminder_email, sender, result)
