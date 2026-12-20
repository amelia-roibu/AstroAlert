# doua cereri simultane pot salva aceleasi date noi: ambele verifica ca randul
# nu exista, apoi ambele il insereaza, iar a doua se loveste de constrangerea de
# unicitate. testele simuleaza determinist "cealalta cerere": chiar inainte ca
# sesiunea noastra sa scrie, o alta conexiune insereaza acelasi rand

from datetime import date, time

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import sessionmaker

from app.database.connection import Base
from app.models import Asteroid, AstronomicalEvent, EclipseSync, NeoApproach
from app.schemas.eclipse import EclipseEvent
from app.schemas.neo import NeoEvent
from app.services import persistence


@pytest.fixture
def engine(tmp_path):
    test_engine = create_engine(f"sqlite:///{tmp_path / 'concurrent.db'}")
    Base.metadata.create_all(bind=test_engine)
    yield test_engine
    test_engine.dispose()


@pytest.fixture
def db_session(engine):
    db = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    yield db
    db.close()


def before_first_write(db, engine, sql, params):
    # executa o singura data, chiar inainte de primul flush al sesiunii,
    # instructiunea "celeilalte cereri", pe o conexiune separata
    def competing_request(session, flush_context, instances):
        with engine.begin() as conn:
            conn.execute(text(sql), params)

    event.listen(db, "before_flush", competing_request, once=True)


NEO_EVENTS = [NeoEvent(id="12345",
                       external_id=f"12345:{epoch}",
                       name="Asteroid Alpha",
                       event_date=date(2026, 12, 5),
                       source="NASA NeoWs",
                       close_approach_date=date(2026, 12, 5),
                       is_potentially_hazardous=True,
                       estimated_diameter_km=0.5,
                       miss_distance_km=5_000_000,
                       relative_velocity_km_h=30_000,
                       orbiting_body="Earth")
              for epoch in (1, 2)]

COMPETING_ASTEROID = ("INSERT INTO asteroids (nasa_id, name, is_potentially_hazardous) "
                      "VALUES ('12345', 'Asteroid Alpha', 1)")

ECLIPSE = EclipseEvent(id="NASA-SOLAR-2024-04-08",
                       name="Total Solar Eclipse of 2024 Apr 08",
                       event_date=date(2024, 4, 8),
                       source="NASA Eclipse Web Site",
                       eclipse_type="solar",
                       eclipse_subtype="total",
                       greatest_eclipse_td=time(18, 18, 29),
                       magnitude=1.057,
                       saros_number=139)

COMPETING_ECLIPSE = ("INSERT INTO astronomical_events (event_type, external_id, name, source, start_date) "
                     "VALUES ('SOLAR_ECLIPSE', 'NASA-SOLAR-2024-04-08', 'Total Solar Eclipse of 2024 Apr 08', "
                     "'NASA Eclipse Web Site', '2024-04-08 00:00:00')")


def test_conflict_is_real_without_retry(db_session, engine):
    # verifica faptul ca simularea chiar produce conflictul reparat mai jos
    before_first_write(db_session, engine, COMPETING_ASTEROID, {})

    with pytest.raises(IntegrityError):
        persistence._persist_neo_events_once(db_session, NEO_EVENTS)


def test_neo_events_are_saved_when_another_request_inserts_the_same_asteroid(db_session, engine):
    before_first_write(db_session, engine, COMPETING_ASTEROID, {})

    processed = persistence.persist_neo_events(db_session, NEO_EVENTS)

    assert (processed.inserted, processed.updated) == (2, 0)
    assert len(processed.new_event_ids) == 2
    assert db_session.query(Asteroid).count() == 1
    assert db_session.query(AstronomicalEvent).count() == 2
    assert db_session.query(NeoApproach).count() == 2


def test_eclipse_is_saved_when_another_request_inserts_the_same_event(db_session, engine):
    before_first_write(db_session, engine, COMPETING_ECLIPSE, {})

    processed = persistence.persist_eclipse_events(db_session, [ECLIPSE])

    # evenimentul inserat de "cealalta cerere" exista deja: la reincercare e completat
    assert (processed.inserted, processed.updated) == (0, 1)
    assert db_session.query(AstronomicalEvent).count() == 1
    # randul inserat de "cealalta cerere" a fost completat cu detaliile eclipsei
    event_row = db_session.query(AstronomicalEvent).one()
    assert event_row.eclipse_detail.saros_number == 139


def test_marking_a_catalog_already_marked_by_another_request(db_session, engine):
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO eclipse_syncs (eclipse_type, catalog_decade) VALUES ('solar', 2021)"))

    persistence.mark_eclipse_catalog_synced(db_session, "solar", 2021)

    assert db_session.query(EclipseSync).count() == 1


def test_retry_gives_up_after_the_maximum_number_of_attempts(db_session):
    attempts = []

    def always_conflicting_save():
        attempts.append(1)
        raise IntegrityError("INSERT ...", {}, Exception("UNIQUE constraint failed"))

    with pytest.raises(IntegrityError):
        persistence.retry_on_conflict(db_session, always_conflicting_save)

    assert len(attempts) == persistence.MAX_SAVE_ATTEMPTS


def test_marking_a_catalog_propagates_other_database_errors(db_session, monkeypatch):
    # doar conflictul de unicitate inseamna "deja marcat"; orice alta eroare
    # trebuie anulata si transmisa mai departe, altfel catalogul ar parea sincronizat
    def failing_commit():
        raise OperationalError("COMMIT", {}, Exception("database is locked"))

    monkeypatch.setattr(db_session, "commit", failing_commit)

    with pytest.raises(OperationalError):
        persistence.mark_eclipse_catalog_synced(db_session, "solar", 2021)

    # fara rollback, marcajul ar ramane in sesiune si ar fi salvat la urmatorul
    # commit, iar catalogul ar parea sincronizat desi importul a esuat
    monkeypatch.undo()
    db_session.commit()
    assert db_session.query(EclipseSync).count() == 0
