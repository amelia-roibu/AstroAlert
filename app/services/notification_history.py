# istoricul notificarilor unui utilizator; doar citire (randurile sunt scrise de notifier)

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import AstronomicalEvent, Notification, Subscription
from app.schemas.notification import NotificationEvent, NotificationResponse


def list_notifications(db: Session, user_id: int, limit: int, offset: int) -> tuple[int, list[NotificationResponse]]:
    # returneaza (cate notificari are utilizatorul, pagina ceruta), cele mai noi primele
    # proprietarul este cel al abonamentului; la stergerea abonamentului dispar si notificarile lui
    total = db.scalar(select(func.count()).select_from(Notification)
                      .join(Subscription, Notification.subscription_id == Subscription.id)
                      .where(Subscription.user_id == user_id))
    found = db.execute(select(Notification, AstronomicalEvent)
                       .join(Subscription, Notification.subscription_id == Subscription.id)
                       .join(AstronomicalEvent, Notification.event_id == AstronomicalEvent.id)
                       .where(Subscription.user_id == user_id)
                       # momentele au precizie de o secunda in SQLite, deci pot fi egale
                       .order_by(Notification.created_at.desc(), Notification.id.desc())
                       .limit(limit).offset(offset))
    return total, [NotificationResponse(id=notification.id,
                                        subscription_id=notification.subscription_id,
                                        status=notification.status,
                                        created_at=notification.created_at,
                                        sent_at=notification.sent_at,
                                        event=NotificationEvent(event_type=event.event_type,
                                                                name=event.name,
                                                                event_date=event.start_date.date()))
                   for notification, event in found]
