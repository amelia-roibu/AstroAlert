# decide daca un eveniment se potriveste unui abonament
# regulile sunt functii pure, cate una pentru fiecare tip; fiecare aplica filtrul din API pe un
# singur eveniment, deci limitele nu pot ajunge diferite intre API si alerte

from sqlalchemy import select, true
from sqlalchemy.orm import Session

from app.models import Subscription
from app.models.subscription import SubscriptionEventType
from app.schemas.cme import CmeEvent
from app.schemas.eclipse import EclipseEvent
from app.schemas.meteor_shower import MeteorShowerEvent
from app.schemas.neo import NeoEvent
from app.schemas.solar_flare import SolarFlareEvent
from app.services.filtering import (filter_cme_events, filter_eclipse_events, filter_meteor_shower_events,
                                    filter_neo_events, filter_solar_flare_events)
from app.services.persistence import StoredEvent, get_event_from_db


def neo_matches(subscription: Subscription, event: NeoEvent) -> bool:
    return bool(filter_neo_events([event],
                                  hazardous_only=bool(subscription.hazardous_only),
                                  max_distance_km=subscription.max_distance_km,
                                  min_diameter_km=subscription.min_diameter_km))


def eclipse_matches(subscription: Subscription, event: EclipseEvent) -> bool:
    # in API tipul eclipsei este in URL, nu in filtru; gol = ambele tipuri
    if subscription.eclipse_type is not None and subscription.eclipse_type != event.eclipse_type:
        return False
    return bool(filter_eclipse_events([event],
                                      eclipse_subtype=subscription.eclipse_subtype,
                                      min_magnitude=subscription.min_magnitude,
                                      visibility_region=subscription.visibility_region))


def meteor_shower_matches(subscription: Subscription, event: MeteorShowerEvent) -> bool:
    return bool(filter_meteor_shower_events([event], min_zhr=subscription.min_zhr))


def solar_flare_matches(subscription: Subscription, event: SolarFlareEvent) -> bool:
    return bool(filter_solar_flare_events([event], min_class=subscription.min_flare_class))


def cme_matches(subscription: Subscription, event: CmeEvent) -> bool:
    # un CME fara viteza se potriveste doar daca abonamentul nu are prag de viteza
    return bool(filter_cme_events([event], min_speed_km_s=subscription.min_cme_speed_km_s))


# EclipseEvent acopera SOLAR_ECLIPSE si LUNAR_ECLIPSE, ca abonamentul ECLIPSE
_RULES = {NeoEvent: (SubscriptionEventType.NEO, neo_matches),
          EclipseEvent: (SubscriptionEventType.ECLIPSE, eclipse_matches),
          MeteorShowerEvent: (SubscriptionEventType.METEOR_SHOWER, meteor_shower_matches),
          SolarFlareEvent: (SubscriptionEventType.SOLAR_FLARE, solar_flare_matches),
          CmeEvent: (SubscriptionEventType.CME, cme_matches)}


def matches(subscription: Subscription, event: StoredEvent) -> bool:
    # doar tipul si criteriile; is_active conteaza la selectie, in find_matching_subscriptions
    event_type, rule = _RULES[type(event)]
    return subscription.event_type == event_type and rule(subscription, event)


def find_matching_subscriptions(db: Session, event_id: int) -> list[Subscription]:
    # abonamentele active, ale tuturor utilizatorilor, care se potrivesc evenimentului
    # SQL alege doar tipul si starea; criteriile raman intr-un singur loc, in functiile de mai sus
    # erorile din get_event_from_db (eveniment inexistent, fara detalii, tip necunoscut) ajung la apelant
    # valorile sunt recitite din baza: modificarile nesalvate (fara flush) ale acestor obiecte se pierd
    event = get_event_from_db(db, event_id)
    event_type, _ = _RULES[type(event)]
    subscriptions = db.scalars(select(Subscription)
                               .where(Subscription.event_type == event_type.value,
                                      Subscription.is_active == true())
                               .order_by(Subscription.id)
                               # criteriile actuale, nu cele ramase in sesiune de la un apel anterior
                               .execution_options(populate_existing=True))
    return [subscription for subscription in subscriptions if matches(subscription, event)]
