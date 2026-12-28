# evenimentele viitoare care se potrivesc deja unui abonament; doar citire
# nu trimite emailuri si nu scrie in notifications sau in outbox

from datetime import date

from sqlalchemy.orm import Session

from app.models.subscription import SubscriptionEventType
from app.services.matching import matches
from app.services.persistence import StoredEvent, get_upcoming_events_from_db
from app.services.subscriptions import get_subscription

# abonamentul ECLIPSE acopera ambele tipuri de eveniment; celelalte au acelasi nume
_EVENT_TYPES = {SubscriptionEventType.ECLIPSE: ("SOLAR_ECLIPSE", "LUNAR_ECLIPSE")}


def list_matching_events(db: Session, user_id: int, subscription_id: int, today: date,
                         limit: int, offset: int) -> tuple[SubscriptionEventType, int, list[StoredEvent]]:
    # returneaza (tipul abonamentului, cate evenimente se potrivesc, pagina ceruta)
    # ridica SubscriptionNotFoundError si pentru abonamentul altui utilizator
    # starea abonamentului nu conteaza: si unul inactiv poate fi verificat
    subscription = get_subscription(db, user_id, subscription_id)
    event_type = SubscriptionEventType(subscription.event_type)
    events = get_upcoming_events_from_db(db, _EVENT_TYPES.get(event_type, (event_type.value,)), today)
    # criteriile raman in Python, ca la emailuri, deci si paginarea se face dupa ele
    matching = [event for event in events if matches(subscription, event)]
    return event_type, len(matching), matching[offset:offset + limit]
