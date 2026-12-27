from datetime import date
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.database.connection import Base
from app.models import Asteroid, AstronomicalEvent, NeoApproach, OutboxMessage
from app.schemas.neo import NeoEvent
from app.services.persistence import SaveResult, persist_neo_events

@pytest.fixture
def db_session(tmp_path):
    # cream o baza de date temporara pentru fiecare test
    database_file = tmp_path / "test_astroalert.db"
    test_engine = create_engine(f"sqlite:///{database_file}")

    Base.metadata.create_all(bind=test_engine)

    TestingSessionLocal = sessionmaker(bind=test_engine,
                                        autoflush=False,
                                        autocommit=False,)

    db = TestingSessionLocal()

    yield db

    db.close()
    Base.metadata.drop_all(bind=test_engine)
    test_engine.dispose()

@pytest.fixture
def sample_events():
    return [
        NeoEvent(id="12345",
                external_id="12345:1794564000000",
                name="Asteroid Alpha",
                event_date=date(2026, 11, 10),
                source="NASA JPL CAD",
                close_approach_date=date(2026, 11, 10),
                is_potentially_hazardous=True,
                estimated_diameter_km=0.5,
                miss_distance_km=5_000_000,
                relative_velocity_km_h=30_000,
                orbiting_body="Earth",),
        NeoEvent(id="12345",
                external_id="12345:1794567600000",
                name="Asteroid Alpha",
                event_date=date(2026, 11, 10),
                source="NASA JPL CAD",
                close_approach_date=date(2026, 11, 10),
                is_potentially_hazardous=True,
                estimated_diameter_km=0.5,
                miss_distance_km=7_000_000,
                relative_velocity_km_h=28_000,
                orbiting_body="Earth",),]

def test_insert_neo_events(db_session, sample_events):
    result = persist_neo_events(db_session, sample_events)

    assert (result.inserted, result.updated) == (2, 0)
    assert len(result.new_event_ids) == 2

    assert db_session.query(Asteroid).count() == 1
    assert db_session.query(AstronomicalEvent).count() == 2
    assert db_session.query(NeoApproach).count() == 2

    asteroid = db_session.query(Asteroid).one()

    assert len(asteroid.approaches) == 2

def test_update_existing_neo_events(db_session, sample_events):
    # prima salvare
    persist_neo_events(db_session, sample_events)

    # modificam datele primei apropieri
    sample_events[0].miss_distance_km = 4_000_000
    sample_events[0].relative_velocity_km_h = 32_000

    # procesam din nou aceleasi evenimente
    persist_neo_events(db_session, sample_events)

    # nu trebuie sa apara duplicate
    assert db_session.query(Asteroid).count() == 1
    assert db_session.query(AstronomicalEvent).count() == 2
    assert db_session.query(NeoApproach).count() == 2

    # verificam daca valorile au fost actualizate
    approach = (db_session.query(NeoApproach)
                .join(AstronomicalEvent)
                .filter(AstronomicalEvent.external_id == sample_events[0].external_id)
                .one())

    assert approach.miss_distance_km == 4_000_000
    assert approach.relative_velocity_km_h == 32_000

def test_rollback_on_error(db_session, sample_events, monkeypatch):
    # simulam o eroare la confirmarea tranzactiei
    def failing_commit():
        raise RuntimeError("Simulated database error")

    monkeypatch.setattr(db_session, "commit", failing_commit)

    with pytest.raises(RuntimeError, match="Simulated database error"):
        persist_neo_events(db_session, sample_events)

    # verificam daca modificarile au fost anulate
    assert db_session.query(Asteroid).count() == 0
    assert db_session.query(AstronomicalEvent).count() == 0
    assert db_session.query(NeoApproach).count() == 0

def test_identical_neo_import_changes_nothing(db_session, sample_events):
    persist_neo_events(db_session, sample_events)

    result = persist_neo_events(db_session, sample_events)

    assert result == SaveResult(0, 0, ())


def test_one_changed_neo_value_counts_as_one_update(db_session, sample_events):
    persist_neo_events(db_session, sample_events)
    sample_events[0].miss_distance_km = 4_000_000

    result = persist_neo_events(db_session, sample_events)

    assert (result.inserted, result.updated, result.new_event_ids) == (0, 1, ())


def test_changed_asteroid_counts_as_update(db_session, sample_events):
    persist_neo_events(db_session, sample_events[:1])
    # doar asteroidul se schimba, apropierea ramane identica
    sample_events[0].estimated_diameter_km = 0.9

    result = persist_neo_events(db_session, sample_events[:1])

    assert (result.inserted, result.updated) == (0, 1)
    assert db_session.query(Asteroid).one().diameter_km == 0.9


def test_new_and_existing_neo_events_are_counted_separately(db_session, sample_events):
    persist_neo_events(db_session, sample_events[:1])

    result = persist_neo_events(db_session, sample_events)

    assert (result.inserted, result.updated) == (1, 0)
    assert len(result.new_event_ids) == 1


def approach(moment: str, designation="2026 YP", **values) -> NeoEvent:
    day = date.fromisoformat(moment[:10])
    return NeoEvent(**{"id": "54691096", "external_id": f"{designation}:{moment}", "name": f"({designation})",
                       "event_date": day, "source": "NASA JPL CAD", "close_approach_date": day,
                       "is_potentially_hazardous": False, "estimated_diameter_km": 0.007,
                       "miss_distance_km": 540_000, "relative_velocity_km_h": 8_358, "orbiting_body": "Earth",
                       **values})


def stored(db_session) -> list[tuple[str, str]]:
    return [(event.external_id, f"{event.start_date:%Y-%m-%d}")
            for event in db_session.query(AstronomicalEvent).order_by(AstronomicalEvent.id)]


@pytest.mark.parametrize("moment, updated", [("2026-12-27T10:09", 0), ("2026-12-28T00:03", 1),
                                             ("2026-12-17T10:04", 1), ("2027-01-06T10:04", 1)])
def test_recalculated_approach_stays_the_same_event(db_session, moment, updated):
    persist_neo_events(db_session, [approach("2026-12-27T10:04")])

    result = persist_neo_events(db_session, [approach(moment)])

    # primul identificator se pastreaza, iar abonatii nu primesc un al doilea mesaj
    assert (result.inserted, result.updated) == (0, updated)
    assert stored(db_session) == [("2026 YP:2026-12-27T10:04", moment[:10])]
    assert db_session.query(OutboxMessage).count() == 1
    # al doilea import identic nu schimba nimic
    assert persist_neo_events(db_session, [approach(moment)]) == SaveResult()


@pytest.mark.parametrize("other", [approach("2026-12-16T10:04"), approach("2027-01-07T10:04"),
                                   approach("2026-12-27T10:04", "2026 YP2"),
                                   approach("2026-12-27T10:05", source="another source")])
def test_a_different_approach_is_a_new_event(db_session, other):
    persist_neo_events(db_session, [approach("2026-12-27T10:04")])

    assert persist_neo_events(db_session, [other]).inserted == 1


def test_numbered_asteroid_keeps_its_approach(db_session):
    persist_neo_events(db_session, [approach("2026-12-27T10:04")])

    # la numerotare se schimba numele si id-ul JPL, nu si desemnarea provizorie
    result = persist_neo_events(db_session, [approach("2026-12-27T10:04", id="20900001", name="900001 (2026 YP)")])

    assert (result.inserted, result.updated) == (0, 1)
    row = db_session.query(NeoApproach).one()
    assert (row.asteroid.nasa_id, row.event.name) == ("20900001", "900001 (2026 YP)")
    assert db_session.query(OutboxMessage).count() == 1


def test_two_near_approaches_are_never_merged(db_session):
    first, second = approach("2026-12-20T10:00"), approach("2026-12-26T10:00")
    assert persist_neo_events(db_session, [first]).inserted == 1

    # a doua apare intr-un import care o contine si pe prima
    assert persist_neo_events(db_session, [second, first]).inserted == 1

    # ambele recalculate: fiecare isi pastreaza evenimentul
    moved = [approach("2026-12-27T10:00"), approach("2026-12-21T10:00")]
    assert persist_neo_events(db_session, moved).inserted == 0
    assert sorted(stored(db_session)) == [("2026 YP:2026-12-20T10:00", "2026-12-21"),
                                          ("2026 YP:2026-12-26T10:00", "2026-12-27")]


def test_one_event_is_not_matched_by_two_approaches(db_session):
    persist_neo_events(db_session, [approach("2026-12-20T10:00")])

    result = persist_neo_events(db_session, [approach("2026-12-21T10:00"), approach("2026-12-26T10:00")])

    assert (result.inserted, result.updated) == (1, 1)
    assert stored(db_session) == [("2026 YP:2026-12-20T10:00", "2026-12-21"),
                                  ("2026 YP:2026-12-26T10:00", "2026-12-26")]


def test_designation_must_match_completely(db_session):
    persist_neo_events(db_session, [approach("2026-12-27T10:04", "2026 YP2")])

    assert persist_neo_events(db_session, [approach("2026-12-27T10:04", "2026 YP")]).inserted == 1
