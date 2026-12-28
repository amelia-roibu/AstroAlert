# logica de salvare in baza de date, fara sa stie nimic
# despre cererile HTTP sau endpoint-uri

from dataclasses import dataclass
from datetime import date, time, datetime, timedelta
from typing import Callable, TypeVar
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app.models import (Asteroid, AstronomicalEvent, NeoApproach, EclipseDetail, MeteorShowerDetail, SolarFlareDetail, CmeDetail, OutboxMessage,)
from app.schemas.neo import NeoEvent
from app.schemas.eclipse import EclipseEvent
from app.schemas.meteor_shower import MeteorShowerEvent
from app.schemas.solar_flare import SolarFlareEvent
from app.schemas.cme import CmeEvent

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


def _add_to_outbox(db: Session, event: AstronomicalEvent) -> None:
    # mesajul pentru notificarea la aparitie a unui eveniment nou (NEO si DONKI)
    # fara commit: se salveaza sau se anuleaza odata cu evenimentul
    db.add(OutboxMessage(event_id=event.id, event_type=event.event_type))


# o apropiere recalculata isi poate schimba data; peste atatea zile este alta apropiere
SAME_APPROACH_DAYS = 10


def _find_recalculated_approach(db: Session, neo_event: NeoEvent, excluded: set[str]) -> AstronomicalEvent | None:
    # external_id = "desemnare:momentul la prima aparitie"; daca NASA corecteaza momentul,
    # evenimentul existent este actualizat, ca sa nu primeasca un al doilea mesaj in outbox
    designation = neo_event.external_id.partition(":")[0]
    date_time = datetime.combine(neo_event.event_date, time.min)
    margin = timedelta(days=SAME_APPROACH_DAYS)
    candidates = (db.query(AstronomicalEvent)
                  .filter(AstronomicalEvent.source == neo_event.source,
                          AstronomicalEvent.external_id.startswith(f"{designation}:", autoescape=True),
                          AstronomicalEvent.start_date.between(date_time - margin, date_time + margin))
                  .order_by(AstronomicalEvent.id)
                  .all())
    return min((event for event in candidates if event.external_id not in excluded),
               key=lambda event: abs(event.start_date - date_time), default=None)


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
        # apropierile din acest import, ca doua dintre ele sa nu ajunga pe acelasi eveniment
        matched_ids = {neo_event.external_id for neo_event in events}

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
            if astronomical_event is None:
                astronomical_event = _find_recalculated_approach(db, neo_event, matched_ids)
                if astronomical_event is not None:
                    matched_ids.add(astronomical_event.external_id)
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
                _add_to_outbox(db, astronomical_event)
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


def persist_meteor_shower_events(db: Session, events: list[MeteorShowerEvent]) -> SaveResult:
    return retry_on_conflict(db, lambda: _persist_meteor_shower_events_once(db, events))

def _persist_meteor_shower_events_once(db: Session, events: list[MeteorShowerEvent]) -> SaveResult:
    # salveaza sau actualizeaza ploile de meteoriti intr-o singura tranzactie
    # si returneaza cate evenimente noi / modificate au fost
    if not events:
        return SaveResult()

    try:
        new_event_ids: list[int] = []
        updated = 0

        for shower in events:
            astronomical_event = (db.query(AstronomicalEvent)
                                    .filter_by(source=shower.source,
                                               external_id=shower.id)
                                    .first())
            is_new = astronomical_event is None
            changed = False
            start_date = datetime.combine(shower.event_date, time.min)

            if is_new:
                astronomical_event = AstronomicalEvent(event_type="METEOR_SHOWER",
                                                        external_id=shower.id,
                                                        name=shower.name,
                                                        source=shower.source,
                                                        start_date=start_date,
                                                        end_date=None,)
                db.add(astronomical_event)

            else:
                changed = _apply(astronomical_event,
                                 event_type="METEOR_SHOWER",
                                 name=shower.name,
                                 start_date=start_date,
                                 end_date=None)

            db.flush()

            detail_values = dict(shower_code=shower.shower_code,
                                 iau_number=shower.iau_number,
                                 peak_at=shower.peak_at,
                                 peak_solar_longitude_deg=shower.peak_solar_longitude_deg,
                                 activity_start=shower.activity_start,
                                 activity_end=shower.activity_end,
                                 zhr=shower.zhr,
                                 radiant_ra_deg=shower.radiant_ra_deg,
                                 radiant_dec_deg=shower.radiant_dec_deg,
                                 velocity_km_s=shower.velocity_km_s,
                                 dataset_edition=shower.dataset_edition)

            detail = (db.query(MeteorShowerDetail)
                        .filter_by(event_id=astronomical_event.id)
                        .first())

            if detail is None:
                db.add(MeteorShowerDetail(event_id=astronomical_event.id, **detail_values))
                changed = True

            else:
                changed |= _apply(detail, **detail_values)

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


def persist_solar_flare_events(db: Session, events: list[SolarFlareEvent]) -> SaveResult:
    return retry_on_conflict(db, lambda: _persist_solar_flare_events_once(db, events))

def _persist_solar_flare_events_once(db: Session, events: list[SolarFlareEvent]) -> SaveResult:
    # salveaza sau actualizeaza flare-urile solare intr-o singura tranzactie
    if not events:
        return SaveResult()

    try:
        new_event_ids: list[int] = []
        updated = 0

        for flare in events:
            astronomical_event = (db.query(AstronomicalEvent)
                                    .filter_by(source=flare.source,
                                               external_id=flare.id)
                                    .first())
            is_new = astronomical_event is None
            changed = False
            start_date = datetime.combine(flare.begin_time.date(), time.min)

            if is_new:
                astronomical_event = AstronomicalEvent(event_type="SOLAR_FLARE",
                                                        external_id=flare.id,
                                                        name=flare.name,
                                                        source=flare.source,
                                                        start_date=start_date,
                                                        end_date=None,)
                db.add(astronomical_event)

            else:
                changed = _apply(astronomical_event,
                                 event_type="SOLAR_FLARE",
                                 name=flare.name,
                                 start_date=start_date,
                                 end_date=None)

            db.flush()

            detail_values = dict(class_type=flare.class_type,
                                 class_letter=flare.class_letter,
                                 class_magnitude=flare.class_magnitude,
                                 begin_time=flare.begin_time,
                                 peak_time=flare.peak_time,
                                 end_time=flare.end_time,
                                 active_region=flare.active_region)

            detail = (db.query(SolarFlareDetail)
                        .filter_by(event_id=astronomical_event.id)
                        .first())

            if detail is None:
                db.add(SolarFlareDetail(event_id=astronomical_event.id, **detail_values))
                changed = True

            else:
                changed |= _apply(detail, **detail_values)

            db.flush()

            if is_new:
                new_event_ids.append(astronomical_event.id)
                _add_to_outbox(db, astronomical_event)
            elif changed:
                updated += 1

        db.commit()
        return SaveResult(inserted=len(new_event_ids),
                          updated=updated,
                          new_event_ids=tuple(new_event_ids))

    except Exception:
        db.rollback()
        raise


def _meteor_shower_event(event: AstronomicalEvent, detail: MeteorShowerDetail) -> MeteorShowerEvent:
    return MeteorShowerEvent(id=event.external_id,
                             name=event.name,
                             event_date=event.start_date.date(),
                             source=event.source,
                             shower_code=detail.shower_code,
                             iau_number=detail.iau_number,
                             peak_at=detail.peak_at,
                             peak_solar_longitude_deg=detail.peak_solar_longitude_deg,
                             activity_start=detail.activity_start,
                             activity_end=detail.activity_end,
                             zhr=detail.zhr,
                             radiant_ra_deg=detail.radiant_ra_deg,
                             radiant_dec_deg=detail.radiant_dec_deg,
                             velocity_km_s=detail.velocity_km_s,
                             dataset_edition=detail.dataset_edition)


def get_meteor_shower_events_from_db(db: Session, year: int) -> list[MeteorShowerEvent]:
    results = (db.query(AstronomicalEvent, MeteorShowerDetail)
                .join(MeteorShowerDetail,
                      AstronomicalEvent.id == MeteorShowerDetail.event_id)
                .filter(AstronomicalEvent.event_type == "METEOR_SHOWER",
                        AstronomicalEvent.start_date >= datetime(year, 1, 1),
                        AstronomicalEvent.start_date < datetime(year + 1, 1, 1))
                .order_by(MeteorShowerDetail.peak_at)
                .all())

    return [_meteor_shower_event(event, detail) for event, detail in results]


def _neo_event(event: AstronomicalEvent, approach: NeoApproach, asteroid: Asteroid) -> NeoEvent:
    # aceleasi campuri ca in clientul JPL (data apropierii = data evenimentului)
    return NeoEvent(id=asteroid.nasa_id,
                    external_id=event.external_id,
                    name=event.name,
                    event_date=event.start_date.date(),
                    source=event.source,
                    close_approach_date=event.start_date.date(),
                    is_potentially_hazardous=asteroid.is_potentially_hazardous,
                    estimated_diameter_km=asteroid.diameter_km,
                    miss_distance_km=approach.miss_distance_km,
                    relative_velocity_km_h=approach.relative_velocity_km_h,
                    orbiting_body=approach.orbiting_body)


def get_neo_events_from_db(db: Session, start_date: date, end_date: date) -> list[NeoEvent]:
    # apropierile NEO cu data in [start_date, end_date], ambele inclusive
    results = (db.query(AstronomicalEvent, NeoApproach, Asteroid)
               .join(NeoApproach, AstronomicalEvent.id == NeoApproach.event_id)
               .join(Asteroid, NeoApproach.asteroid_id == Asteroid.id)
               .filter(AstronomicalEvent.event_type == "NEO",
                       AstronomicalEvent.start_date >= datetime.combine(start_date, time.min),
                       AstronomicalEvent.start_date < datetime.combine(end_date + timedelta(days=1), time.min))
               .order_by(AstronomicalEvent.start_date, AstronomicalEvent.name)
               .all())

    return [_neo_event(event, approach, asteroid) for event, approach, asteroid in results]


def _eclipse_event(event: AstronomicalEvent, detail: EclipseDetail) -> EclipseEvent:
    return EclipseEvent(id=event.external_id,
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


def get_eclipse_events_from_db(db: Session, eclipse_type: str, year: int) -> list[EclipseEvent]:
    results = (db.query(AstronomicalEvent, EclipseDetail)
                .join(EclipseDetail,
                      AstronomicalEvent.id == EclipseDetail.event_id)
                .filter(AstronomicalEvent.event_type == f"{eclipse_type.upper()}_ECLIPSE",
                                 AstronomicalEvent.start_date >= datetime(year, 1, 1),
                                 AstronomicalEvent.start_date < datetime(year + 1, 1, 1))
                .order_by(AstronomicalEvent.start_date)
                .all())

    return [_eclipse_event(event, detail) for event, detail in results]


def persist_cme_events(db: Session, events: list[CmeEvent]) -> SaveResult:
    return retry_on_conflict(db, lambda: _persist_cme_events_once(db, events))

def _persist_cme_events_once(db: Session, events: list[CmeEvent]) -> SaveResult:
    # salveaza sau actualizeaza CME-urile intr-o singura tranzactie
    if not events:
        return SaveResult()

    try:
        new_event_ids: list[int] = []
        updated = 0

        for cme in events:
            astronomical_event = (db.query(AstronomicalEvent)
                                    .filter_by(source=cme.source,
                                               external_id=cme.id)
                                    .first())
            is_new = astronomical_event is None
            changed = False
            start_date = datetime.combine(cme.start_time.date(), time.min)

            if is_new:
                astronomical_event = AstronomicalEvent(event_type="CME",
                                                        external_id=cme.id,
                                                        name=cme.name,
                                                        source=cme.source,
                                                        start_date=start_date,
                                                        end_date=None,)
                db.add(astronomical_event)

            else:
                changed = _apply(astronomical_event,
                                 event_type="CME",
                                 name=cme.name,
                                 start_date=start_date,
                                 end_date=None)

            db.flush()

            detail_values = dict(start_time=cme.start_time,
                                 speed_km_s=cme.speed_km_s,
                                 half_angle_deg=cme.half_angle_deg,
                                 cme_type=cme.cme_type,
                                 analysis_feature_code=cme.analysis_feature_code,
                                 analysis_submission_time=cme.analysis_submission_time,
                                 earth_impact=cme.earth_impact,
                                 earth_arrival_time=cme.earth_arrival_time,
                                 earth_impact_model_completion_time=cme.earth_impact_model_completion_time,
                                 earth_impact_simulation_id=cme.earth_impact_simulation_id,
                                 earth_impact_simulation_au=cme.earth_impact_simulation_au,
                                 earth_impact_feature_code=cme.earth_impact_feature_code)

            detail = (db.query(CmeDetail)
                        .filter_by(event_id=astronomical_event.id)
                        .first())

            if detail is None:
                db.add(CmeDetail(event_id=astronomical_event.id, **detail_values))
                changed = True

            else:
                changed |= _apply(detail, **detail_values)

            db.flush()

            if is_new:
                new_event_ids.append(astronomical_event.id)
                _add_to_outbox(db, astronomical_event)
            elif changed:
                updated += 1

        db.commit()
        return SaveResult(inserted=len(new_event_ids),
                          updated=updated,
                          new_event_ids=tuple(new_event_ids))

    except Exception:
        db.rollback()
        raise


def _solar_flare_event(event: AstronomicalEvent, detail: SolarFlareDetail) -> SolarFlareEvent:
    return SolarFlareEvent(id=event.external_id,
                           name=event.name,
                           event_date=event.start_date.date(),
                           source=event.source,
                           class_type=detail.class_type,
                           class_letter=detail.class_letter,
                           class_magnitude=detail.class_magnitude,
                           begin_time=detail.begin_time,
                           peak_time=detail.peak_time,
                           end_time=detail.end_time,
                           active_region=detail.active_region)


def get_solar_flare_events_from_db(db: Session, start_date: date, end_date: date) -> list[SolarFlareEvent]:
    # flare-urile cu data begin_time in [start_date, end_date], ambele inclusive
    results = (db.query(AstronomicalEvent, SolarFlareDetail)
               .join(SolarFlareDetail, AstronomicalEvent.id == SolarFlareDetail.event_id)
               .filter(AstronomicalEvent.event_type == "SOLAR_FLARE",
                       AstronomicalEvent.start_date >= datetime.combine(start_date, time.min),
                       AstronomicalEvent.start_date < datetime.combine(end_date + timedelta(days=1), time.min))
               .order_by(SolarFlareDetail.begin_time, AstronomicalEvent.external_id)
               .all())

    return [_solar_flare_event(event, detail) for event, detail in results]


def _cme_event(event: AstronomicalEvent, detail: CmeDetail) -> CmeEvent:
    return CmeEvent(id=event.external_id,
                    name=event.name,
                    event_date=event.start_date.date(),
                    source=event.source,
                    start_time=detail.start_time,
                    speed_km_s=detail.speed_km_s,
                    half_angle_deg=detail.half_angle_deg,
                    cme_type=detail.cme_type,
                    analysis_feature_code=detail.analysis_feature_code,
                    analysis_submission_time=detail.analysis_submission_time,
                    earth_impact=detail.earth_impact,
                    earth_arrival_time=detail.earth_arrival_time,
                    earth_impact_model_completion_time=detail.earth_impact_model_completion_time,
                    earth_impact_simulation_id=detail.earth_impact_simulation_id,
                    earth_impact_simulation_au=detail.earth_impact_simulation_au,
                    earth_impact_feature_code=detail.earth_impact_feature_code)


def get_cme_events_from_db(db: Session, start_date: date, end_date: date) -> list[CmeEvent]:
    # CME-urile cu data start_time in [start_date, end_date], ambele inclusive
    results = (db.query(AstronomicalEvent, CmeDetail)
               .join(CmeDetail, AstronomicalEvent.id == CmeDetail.event_id)
               .filter(AstronomicalEvent.event_type == "CME",
                       AstronomicalEvent.start_date >= datetime.combine(start_date, time.min),
                       AstronomicalEvent.start_date < datetime.combine(end_date + timedelta(days=1), time.min))
               .order_by(CmeDetail.start_time, AstronomicalEvent.external_id)
               .all())

    return [_cme_event(event, detail) for event, detail in results]


class EventNotFoundError(LookupError):
    """No event has this id."""


class EventDetailsMissingError(LookupError):
    """The event exists, but its details row does not."""


class UnknownEventTypeError(ValueError):
    """The event has a type that this application does not know."""


StoredEvent = NeoEvent | EclipseEvent | MeteorShowerEvent | SolarFlareEvent | CmeEvent

# pentru fiecare event_type: tabela cu detalii si conversia in schema
_EVENT_READERS = {"NEO": (NeoApproach, _neo_event),
                  "SOLAR_ECLIPSE": (EclipseDetail, _eclipse_event),
                  "LUNAR_ECLIPSE": (EclipseDetail, _eclipse_event),
                  "METEOR_SHOWER": (MeteorShowerDetail, _meteor_shower_event),
                  "SOLAR_FLARE": (SolarFlareDetail, _solar_flare_event),
                  "CME": (CmeDetail, _cme_event)}


def get_event_from_db(db: Session, event_id: int) -> StoredEvent:
    # un eveniment dupa id-ul din astronomical_events, cu aceleasi campuri ca in listele de mai sus
    # erori explicite: un eveniment care nu poate fi citit nu trebuie confundat cu unul fara potriviri
    # populate_existing: valorile din baza, nu cele ramase in sesiune de la o citire anterioara
    event = db.get(AstronomicalEvent, event_id, populate_existing=True)
    if event is None:
        raise EventNotFoundError(f"Event {event_id} does not exist")

    if event.event_type not in _EVENT_READERS:
        raise UnknownEventTypeError(f"Event {event_id} has the unknown type {event.event_type!r}")
    detail_model, to_schema = _EVENT_READERS[event.event_type]

    detail = db.get(detail_model, event_id, populate_existing=True)
    if detail is None:
        raise EventDetailsMissingError(f"Event {event_id} ({event.event_type}) has no {detail_model.__tablename__} row")
    if detail_model is NeoApproach:
        # diametrul si indicatorul de pericol sunt in tabela asteroizilor
        return to_schema(event, detail, db.get(Asteroid, detail.asteroid_id, populate_existing=True))
    return to_schema(event, detail)


def get_upcoming_events_from_db(db: Session, event_types: tuple[str, ...], today: date) -> list[StoredEvent]:
    # evenimentele cu data today sau mai tarziu, dintr-o singura interogare
    # ca in listele publice, un eveniment fara detalii este omis (get_event_from_db da eroare)
    # event_types: tipuri cu aceeasi tabela de detalii (de ex. ambele tipuri de eclipsa)
    [(detail_model, to_schema)] = {_EVENT_READERS[event_type] for event_type in event_types}
    query = select(AstronomicalEvent, detail_model).join(detail_model, AstronomicalEvent.id == detail_model.event_id)
    if detail_model is NeoApproach:
        # diametrul si indicatorul de pericol sunt in tabela asteroizilor
        query = query.join(Asteroid, NeoApproach.asteroid_id == Asteroid.id).add_columns(Asteroid)
    rows = db.execute(query.where(AstronomicalEvent.event_type.in_(event_types),
                                  AstronomicalEvent.start_date >= datetime.combine(today, time.min))
                      .order_by(AstronomicalEvent.start_date, AstronomicalEvent.id))
    return [to_schema(*row) for row in rows]
