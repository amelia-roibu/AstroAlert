# outbox-ul tranzactional: un eveniment nou NEO sau DONKI si mesajul lui se salveaza
# impreuna sau deloc; actualizarile, eclipsele si ploile de meteoriti nu scriu mesaje

import threading
from dataclasses import dataclass
from datetime import date, datetime, time
from types import ModuleType
from typing import Callable

import pytest
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import sessionmaker

from app.database.connection import Base
from app.jobs import cmes, neo, solar_flares
from app.models import (Asteroid, AstronomicalEvent, CmeDetail, IngestionRun, NeoApproach,
                        OutboxMessage, SolarFlareDetail)
from app.schemas.cme import CmeEvent
from app.schemas.eclipse import EclipseEvent
from app.schemas.neo import NeoEvent
from app.schemas.solar_flare import SolarFlareEvent
from app.services import persistence
from app.services.ingestion_runs import utc_now
from app.services.meteor_dataset import load_meteor_dataset
from app.services.meteor_showers import generate_occurrences, to_meteor_shower_event
from app.services.persistence import SaveResult


def neo_event(number: int) -> NeoEvent:
    return NeoEvent(id=f"1000{number}", external_id=f"1000{number}:1", name=f"Asteroid {number}",
                    event_date=date(2026, 12, 5), source="NASA JPL CAD",
                    close_approach_date=date(2026, 12, 5), is_potentially_hazardous=True,
                    estimated_diameter_km=0.5, miss_distance_km=5_000_000,
                    relative_velocity_km_h=30_000, orbiting_body="Earth")


def flare_event(number: int) -> SolarFlareEvent:
    begin = datetime(2026, 12, 5, number)
    return SolarFlareEvent(id=f"{begin.isoformat()}-FLR-001", name="M1.5 solar flare",
                           event_date=begin.date(), source="NASA DONKI", class_type="M1.5",
                           class_letter="M", class_magnitude=1.5, begin_time=begin, peak_time=begin)


def cme_event(number: int) -> CmeEvent:
    start = datetime(2026, 12, 5, number)
    return CmeEvent(id=f"{start.isoformat()}-CME-001", name=f"CME {start:%Y-%m-%d %H:%M} UTC",
                    event_date=start.date(), source="NASA DONKI", start_time=start,
                    earth_impact="not_modeled")


@dataclass(frozen=True)
class Source:
    event_type: str
    make_event: Callable
    persist_name: str
    detail: type
    # o valoare revizuita de sursa la un import ulterior
    revision: dict
    job: ModuleType
    fetch_name: str

    def persist(self, db, events) -> SaveResult:
        return getattr(persistence, self.persist_name)(db, events)

    def events(self, *numbers: int) -> list:
        return [self.make_event(number) for number in numbers]


SOURCES = [Source("NEO", neo_event, "persist_neo_events", NeoApproach,
                  {"miss_distance_km": 4_000_000}, neo, "fetch_close_approaches"),
           Source("SOLAR_FLARE", flare_event, "persist_solar_flare_events", SolarFlareDetail,
                  {"end_time": datetime(2026, 12, 5, 20)}, solar_flares, "fetch_solar_flares"),
           Source("CME", cme_event, "persist_cme_events", CmeDetail,
                  {"speed_km_s": 900.0}, cmes, "fetch_cmes")]


@pytest.fixture(params=SOURCES, ids=lambda source: source.event_type)
def source(request):
    return request.param


@pytest.fixture
def session_factory(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'outbox.db'}")

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, record):
        connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(bind=engine)
    yield sessionmaker(bind=engine, autoflush=False, autocommit=False)
    engine.dispose()


def save(session_factory, source, events) -> SaveResult:
    with session_factory() as db:
        return source.persist(db, events)


def messages(session_factory) -> list[OutboxMessage]:
    with session_factory() as db:
        return db.query(OutboxMessage).order_by(OutboxMessage.id).all()


def counts(session_factory, source) -> tuple[int, int, int]:
    # evenimente, detalii, mesaje; citite pe alta conexiune, deci doar ce s-a salvat
    with session_factory() as db:
        return tuple(db.query(model).count()
                     for model in (AstronomicalEvent, source.detail, OutboxMessage))


# ---------- evenimente noi si importuri repetate ----------

def test_every_new_event_gets_one_unprocessed_message(session_factory, source):
    before = utc_now().replace(microsecond=0)

    result = save(session_factory, source, source.events(1, 2))

    rows = messages(session_factory)
    assert len(rows) == 2
    assert tuple(row.event_id for row in rows) == result.new_event_ids
    assert {row.event_type for row in rows} == {source.event_type}
    assert all(row.processed_at is None for row in rows)
    # created_at vine din baza de date, in UTC, cu precizie de o secunda
    assert all(before <= row.created_at <= utc_now() for row in rows)


def test_identical_import_adds_no_message(session_factory, source):
    save(session_factory, source, source.events(1, 2))

    assert save(session_factory, source, source.events(1, 2)) == SaveResult()

    assert counts(session_factory, source) == (2, 2, 2)


def test_updated_event_adds_no_message(session_factory, source):
    save(session_factory, source, source.events(1))
    revised = source.make_event(1).model_copy(update=source.revision)

    result = save(session_factory, source, [revised])

    assert (result.inserted, result.updated) == (0, 1)
    assert counts(session_factory, source) == (1, 1, 1)


def test_mixed_import_adds_messages_only_for_new_events(session_factory, source):
    save(session_factory, source, source.events(1))
    revised = source.make_event(1).model_copy(update=source.revision)

    result = save(session_factory, source, [revised, source.make_event(2)])

    assert (result.inserted, result.updated) == (1, 1)
    assert [row.event_id for row in messages(session_factory)][1:] == list(result.new_event_ids)
    assert counts(session_factory, source) == (2, 2, 2)


def test_same_event_twice_in_one_import_gets_one_message(session_factory, source):
    save(session_factory, source, source.events(1, 1))

    assert counts(session_factory, source) == (1, 1, 1)


def test_processed_message_is_not_changed_by_a_new_import(session_factory, source):
    save(session_factory, source, source.events(1))
    processed_at = datetime(2026, 12, 6, 7, 0)
    with session_factory() as db:
        db.query(OutboxMessage).one().processed_at = processed_at
        db.commit()

    save(session_factory, source, [source.make_event(1).model_copy(update=source.revision)])

    (row,) = messages(session_factory)
    assert row.processed_at == processed_at


def test_event_saved_before_the_outbox_existed_gets_no_message(session_factory, source):
    save(session_factory, source, source.events(1))
    with session_factory() as db:
        db.query(OutboxMessage).delete()
        db.commit()

    save(session_factory, source, source.events(1))

    assert counts(session_factory, source) == (1, 1, 0)


def test_later_cme_impact_prediction_adds_no_message(session_factory):
    # limitare asumata (README 3.3): predictia de impact aparuta la o actualizare
    # nu produce o noua notificare
    cme = SOURCES[2]
    save(session_factory, cme, cme.events(1))
    predicted = cme.make_event(1).model_copy(update={"earth_impact": "impact",
                                                     "earth_arrival_time": datetime(2026, 12, 7)})

    result = save(session_factory, cme, [predicted])

    assert (result.inserted, result.updated) == (0, 1)
    with session_factory() as db:
        assert db.query(CmeDetail).one().earth_impact == "impact"
    assert counts(session_factory, cme) == (1, 1, 1)


def test_eclipses_and_meteor_showers_write_no_messages(session_factory):
    # aceste surse vor folosi reamintiri, nu notificari la aparitie
    eclipse = EclipseEvent(id="NASA-SOLAR-2024-04-08", name="Total Solar Eclipse of 2024 Apr 08",
                           event_date=date(2024, 4, 8), source="NASA Eclipse Web Site",
                           eclipse_type="solar", eclipse_subtype="total",
                           greatest_eclipse_td=time(18, 18, 29), magnitude=1.057, saros_number=139)
    dataset = load_meteor_dataset()
    showers = [to_meteor_shower_event(occurrence, dataset.source.edition)
               for occurrence in generate_occurrences(dataset.showers, 2026, 2026)]

    with session_factory() as db:
        assert persistence.persist_eclipse_events(db, [eclipse]).inserted == 1
        assert persistence.persist_meteor_shower_events(db, showers).inserted == 9

    assert messages(session_factory) == []


# ---------- atomicitate ----------

@pytest.fixture
def failing_second_message(source):
    # al doilea mesaj esueaza la inserare; retine ce era deja scris in tranzactie
    written = []

    def fail(mapper, connection, message):
        written.append(tuple(connection.scalar(select(func.count()).select_from(model))
                             for model in (AstronomicalEvent, source.detail, OutboxMessage)))
        if len(written) == 2:
            raise OperationalError("INSERT INTO outbox", {}, Exception("disk I/O error"))

    event.listen(OutboxMessage, "before_insert", fail)
    yield written
    event.remove(OutboxMessage, "before_insert", fail)


def test_failed_message_insert_rolls_back_events_and_details(session_factory, source,
                                                             failing_second_message):
    with pytest.raises(OperationalError):
        save(session_factory, source, source.events(1, 2))

    # evenimentele si detaliile fusesera deja scrise in tranzactie, apoi au fost anulate
    assert failing_second_message[-1][:2] == (2, 2)
    assert counts(session_factory, source) == (0, 0, 0)
    with session_factory() as db:
        assert db.query(Asteroid).count() == 0


def test_failed_message_insert_keeps_previously_saved_data(session_factory, source, monkeypatch):
    save(session_factory, source, source.events(1))

    def fail(db, new_event):
        raise OperationalError("INSERT INTO outbox", {}, Exception("disk I/O error"))

    monkeypatch.setattr(persistence, "_add_to_outbox", fail)
    revised = source.make_event(1).model_copy(update=source.revision)
    with pytest.raises(OperationalError):
        save(session_factory, source, [revised, source.make_event(2)])

    assert counts(session_factory, source) == (1, 1, 1)
    (field, revised_value), = source.revision.items()
    with session_factory() as db:
        assert getattr(db.query(source.detail).one(), field) != revised_value


def test_failed_commit_rolls_back_events_details_and_messages(session_factory, source):
    written = []

    def fail(session):
        session.flush()
        written.append(tuple(session.query(model).count()
                             for model in (AstronomicalEvent, source.detail, OutboxMessage)))
        raise OperationalError("COMMIT", {}, Exception("database is locked"))

    with session_factory() as db:
        event.listen(db, "before_commit", fail)
        with pytest.raises(OperationalError):
            source.persist(db, source.events(1, 2))

    assert written == [(2, 2, 2)]
    assert counts(session_factory, source) == (0, 0, 0)


def test_job_run_is_failed_when_the_message_insert_fails(session_factory, source, monkeypatch,
                                                         failing_second_message):
    monkeypatch.setattr(source.job, source.fetch_name, lambda *args: source.events(1, 2))

    with pytest.raises(OperationalError):
        source.job.run(session_factory)

    with session_factory() as db:
        run = db.query(IngestionRun).one()
        assert (run.status, run.error_type) == ("failed", "db_error")
    assert counts(session_factory, source) == (0, 0, 0)


def test_second_job_run_adds_no_message(session_factory, source, monkeypatch):
    monkeypatch.setattr(source.job, source.fetch_name, lambda *args: source.events(1, 2))

    source.job.run(session_factory)
    source.job.run(session_factory)

    assert counts(session_factory, source) == (2, 2, 2)


# ---------- concurenta ----------

def compete_before_first_write(db, session_factory, source, events):
    # celalalt import se termina complet intre verificarea si prima scriere a sesiunii noastre
    def competing_import(session, flush_context, instances):
        save(session_factory, source, events)

    event.listen(db, "before_flush", competing_import, once=True)


def test_conflict_is_real_without_retry(session_factory, source):
    persist_once = getattr(persistence, f"_{source.persist_name}_once")
    with session_factory() as db:
        compete_before_first_write(db, session_factory, source, source.events(1))
        with pytest.raises(IntegrityError):
            persist_once(db, source.events(1))


def test_competing_import_of_the_same_events_leaves_one_message_each(session_factory, source):
    with session_factory() as db:
        compete_before_first_write(db, session_factory, source, source.events(1, 2))
        result = source.persist(db, source.events(1, 2))

    assert result == SaveResult()
    assert counts(session_factory, source) == (2, 2, 2)


def test_retry_after_a_conflict_adds_messages_only_for_the_remaining_events(session_factory, source):
    # celalalt import salveaza doar primul eveniment; la reincercare, doar al doilea e nou
    with session_factory() as db:
        compete_before_first_write(db, session_factory, source, source.events(1))
        result = source.persist(db, source.events(1, 2))

    assert (result.inserted, result.updated) == (1, 0)
    assert counts(session_factory, source) == (2, 2, 2)
    assert messages(session_factory)[1].event_id == result.new_event_ids[0]


def test_two_threads_importing_the_same_events(session_factory, source):
    barrier = threading.Barrier(2, timeout=10)
    results, errors = [], []

    def import_events():
        try:
            with session_factory() as db:
                barrier.wait()
                results.append(source.persist(db, source.events(1, 2)))
        except Exception as error:
            errors.append(error)

    threads = [threading.Thread(target=import_events) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    assert sum(result.inserted for result in results) == 2
    assert counts(session_factory, source) == (2, 2, 2)


# ---------- constrangeri ----------

def test_database_rejects_a_second_message_for_the_same_event(session_factory, source):
    result = save(session_factory, source, source.events(1))

    with session_factory() as db:
        db.add(OutboxMessage(event_id=result.new_event_ids[0], event_type=source.event_type))
        with pytest.raises(IntegrityError):
            db.commit()


def test_database_rejects_a_message_without_an_event(session_factory):
    with session_factory() as db:
        db.add(OutboxMessage(event_id=999, event_type="NEO"))
        with pytest.raises(IntegrityError):
            db.commit()
