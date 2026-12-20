# logica de salvare in baza de date, fara sa stie nimic
# despre cererile HTTP sau endpoint-uri

from dataclasses import dataclass
from datetime import time, datetime
from typing import Callable, TypeVar
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app.models import (Asteroid, AstronomicalEvent, NeoApproach, EclipseDetail, EclipseSync,)
from app.schemas.neo import NeoEvent
from app.schemas.eclipse import EclipseEvent

T = TypeVar("T")

# de cate ori incercam o salvare care s-a lovit de o constrangere de unicitate
MAX_SAVE_ATTEMPTS = 3

def retry_on_conflict(db: Session, save: Callable[[], T]) -> T:
    # salvarea verifica intai daca randul exista, apoi il insereaza; doua cereri
    # simultane pot trece amandoua de verificare, iar a doua primeste IntegrityError
    # dupa rollback randul exista deja, deci la reincercare se face update
    for attempt in range(1, MAX_SAVE_ATTEMPTS + 1):
        try:
            return save()
        except IntegrityError:
            db.rollback()
            if attempt == MAX_SAVE_ATTEMPTS:
                raise


@dataclass(frozen=True)
class SaveResult:
    # inserted = evenimente noi; updated = evenimente existente ale caror valori
    # salvate s-au schimbat cu adevarat; new_event_ids = id-urile celor noi
    inserted: int = 0
    updated: int = 0
    new_event_ids: tuple[int, ...] = ()


def _apply(row, **values) -> bool:
    # seteaza doar valorile care difera; returneaza True daca s-a schimbat ceva
    changed = False
    for name, value in values.items():
        if getattr(row, name) != value:
            setattr(row, name, value)
            changed = True
    return changed


def persist_neo_events(db: Session, events: list[NeoEvent]) -> SaveResult:
    return retry_on_conflict(db, lambda: _persist_neo_events_once(db, events))

def _persist_neo_events_once(db: Session, events: list[NeoEvent]) -> SaveResult:
    # salveaza sau updateaza Neo events in baza de date intr-o singura tranzactie
    # si returneaza cate evenimente noi / modificate au fost
    if not events:
        return SaveResult()

    try:
        new_event_ids: list[int] = []
        updated = 0
        # asteroizii modificati in aceasta salvare: schimbarea lor conteaza
        # pentru toate evenimentele existente ale asteroidului
        changed_asteroids: set[int] = set()

        for neo_event in events:
            asteroid = (db.query(Asteroid)
                        .filter_by(nasa_id=neo_event.id)
                        .first())
            if asteroid is None:
                asteroid = Asteroid(nasa_id=neo_event.id,
                                    name=neo_event.name,
                                    diameter_km=neo_event.estimated_diameter_km,
                                    is_potentially_hazardous=neo_event.is_potentially_hazardous,)
                db.add(asteroid)

            else:
                if _apply(asteroid,
                          name=neo_event.name,
                          diameter_km=neo_event.estimated_diameter_km,
                          is_potentially_hazardous=neo_event.is_potentially_hazardous):
                    changed_asteroids.add(asteroid.id)

            db.flush()

            astronomical_event = (db.query(AstronomicalEvent)
                                  .filter_by(source=neo_event.source,
                                             external_id=neo_event.external_id)
                                  .first())
            is_new = astronomical_event is None
            changed = False

            if is_new:
                astronomical_event = AstronomicalEvent(event_type="NEO",
                                                        external_id=neo_event.external_id,
                                                        name=neo_event.name,
                                                        source=neo_event.source,
                                                        start_date=datetime.combine(neo_event.event_date, time.min),)
                db.add(astronomical_event)

            else:
                changed = _apply(astronomical_event,
                                 name=neo_event.name,
                                 start_date=datetime.combine(neo_event.event_date, time.min))

            db.flush()

            neo_approach = (db.query(NeoApproach)
                            .filter_by(event_id=astronomical_event.id)
                            .first())

            if neo_approach is None:
                neo_approach = NeoApproach(event=astronomical_event,
                                            asteroid=asteroid,
                                            miss_distance_km=neo_event.miss_distance_km,
                                            relative_velocity_km_h=neo_event.relative_velocity_km_h,
                                            orbiting_body=neo_event.orbiting_body,)
                db.add(neo_approach)
                changed = True

            else:
                changed |= _apply(neo_approach,
                                  asteroid_id=asteroid.id,
                                  miss_distance_km=neo_event.miss_distance_km,
                                  relative_velocity_km_h=neo_event.relative_velocity_km_h,
                                  orbiting_body=neo_event.orbiting_body)

            db.flush()

            if is_new:
                new_event_ids.append(astronomical_event.id)
            elif changed or asteroid.id in changed_asteroids:
                updated += 1

        db.commit()
        return SaveResult(inserted=len(new_event_ids),
                          updated=updated,
                          new_event_ids=tuple(new_event_ids))

    except Exception:
        db.rollback()
        raise


def persist_eclipse_events(db: Session, events: list[EclipseEvent]) -> SaveResult:
    return retry_on_conflict(db, lambda: _persist_eclipse_events_once(db, events))

def _persist_eclipse_events_once(db: Session, events: list[EclipseEvent]) -> SaveResult:
    # salveaza sau actualizeaza eclipsele intr-o singura tranzactie
    # si returneaza cate evenimente noi / modificate au fost
    if not events:
        return SaveResult()

    try:
        new_event_ids: list[int] = []
        updated = 0

        for eclipse in events:
            astronomical_event = (db.query(AstronomicalEvent)
                                    .filter_by(
                                        source=eclipse.source,
                                        external_id=eclipse.id)
                                    .first())
            is_new = astronomical_event is None
            changed = False

            if is_new:
                astronomical_event = AstronomicalEvent(event_type=f"{eclipse.eclipse_type.upper()}_ECLIPSE",
                                                        external_id=eclipse.id,
                                                        name=eclipse.name,
                                                        source=eclipse.source,
                                                        start_date=datetime.combine(
                                                            eclipse.event_date,
                                                            time.min),)
                db.add(astronomical_event)

            else:
                changed = _apply(astronomical_event,
                                 event_type=f"{eclipse.eclipse_type.upper()}_ECLIPSE",
                                 name=eclipse.name,
                                 start_date=datetime.combine(eclipse.event_date, time.min))

            db.flush()

            eclipse_detail = (db.query(EclipseDetail)
                            .filter_by(event_id=astronomical_event.id)
                            .first())

            if eclipse_detail is None:
                eclipse_detail = EclipseDetail(event_id=astronomical_event.id,
                                                eclipse_type=eclipse.eclipse_type,
                                                eclipse_subtype=eclipse.eclipse_subtype,
                                                greatest_eclipse_td=eclipse.greatest_eclipse_td,
                                                magnitude=eclipse.magnitude,
                                                saros_number=eclipse.saros_number,
                                                duration=eclipse.duration,
                                                visibility_regions=eclipse.visibility_regions,)
                db.add(eclipse_detail)
                changed = True

            else:
                changed |= _apply(eclipse_detail,
                                  eclipse_type=eclipse.eclipse_type,
                                  eclipse_subtype=eclipse.eclipse_subtype,
                                  greatest_eclipse_td=eclipse.greatest_eclipse_td,
                                  magnitude=eclipse.magnitude,
                                  saros_number=eclipse.saros_number,
                                  duration=eclipse.duration,
                                  visibility_regions=eclipse.visibility_regions)

            db.flush()

            if is_new:
                new_event_ids.append(astronomical_event.id)
            elif changed:
                updated += 1

        db.commit()
        return SaveResult(inserted=len(new_event_ids),
                          updated=updated,
                          new_event_ids=tuple(new_event_ids))

    except Exception:
        db.rollback()
        raise


def is_eclipse_catalog_synced(db: Session, eclipse_type: str, catalog_decade: int) -> bool:
    return (db.query(EclipseSync)
            .filter_by(eclipse_type=eclipse_type,
                       catalog_decade=catalog_decade)
            .first()
            is not None )

def mark_eclipse_catalog_synced(db: Session, eclipse_type: str, catalog_decade: int) -> None:
    try:
        synchronization = EclipseSync(eclipse_type=eclipse_type,
                                      catalog_decade=catalog_decade)
        db.add(synchronization)
        db.commit()

    except IntegrityError:
        # alta cerere a marcat deja catalogul ca sincronizat: rezultatul e acelasi
        db.rollback()

    except Exception:
        db.rollback()
        raise

def get_eclipse_events_from_db(db: Session, eclipse_type: str, year: int) -> list[EclipseEvent]:
    results = (db.query(AstronomicalEvent, EclipseDetail)
                .join(EclipseDetail,
                      AstronomicalEvent.id == EclipseDetail.event_id)
                .filter(AstronomicalEvent.event_type == f"{eclipse_type.upper()}_ECLIPSE",
                                 AstronomicalEvent.start_date >= datetime(year, 1, 1),
                                 AstronomicalEvent.start_date < datetime(year + 1, 1, 1))
                .order_by(AstronomicalEvent.start_date)
                .all())

    return [EclipseEvent(id=event.external_id,
                        name=event.name,
                        event_date=event.start_date.date(),
                        source=event.source,
                        eclipse_type=detail.eclipse_type,
                        eclipse_subtype=detail.eclipse_subtype,
                        greatest_eclipse_td=detail.greatest_eclipse_td,
                        magnitude=detail.magnitude,
                        saros_number=detail.saros_number,
                        duration=detail.duration,
                        visibility_regions=detail.visibility_regions)
        for event, detail in results]
