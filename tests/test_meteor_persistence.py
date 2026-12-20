from datetime import date

import pytest
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.database.connection import Base
from app.models import AstronomicalEvent, MeteorShowerDetail
from app.services import persistence
from app.services.meteor_dataset import load_meteor_dataset
from app.services.meteor_showers import generate_occurrences, to_meteor_shower_event
from app.services.persistence import SaveResult


@pytest.fixture
def engine(tmp_path):
    test_engine = create_engine(f"sqlite:///{tmp_path / 'meteors.db'}")
    Base.metadata.create_all(bind=test_engine)
    yield test_engine
    test_engine.dispose()


@pytest.fixture
def db_session(engine):
    db = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    yield db
    db.close()


def make_events(first_year, last_year):
    dataset = load_meteor_dataset()
    return [to_meteor_shower_event(o, dataset.source.edition)
            for o in generate_occurrences(dataset.showers, first_year, last_year)]


def test_insert_nine_per_year(db_session):
    events = make_events(2025, 2027)

    result = persistence.persist_meteor_shower_events(db_session, events)

    assert (result.inserted, result.updated) == (27, 0)
    assert len(result.new_event_ids) == 27
    assert db_session.query(AstronomicalEvent).count() == 27
    assert db_session.query(MeteorShowerDetail).count() == 27
    row = db_session.query(AstronomicalEvent).filter_by(external_id="IMO-PER-2026").one()
    assert row.event_type == "METEOR_SHOWER"
    assert row.source == "IMO Meteor Shower Calendar"
    assert row.end_date is None
    assert row.start_date.hour == 0 and row.start_date.minute == 0


def test_identical_reimport_changes_nothing(db_session):
    events = make_events(2026, 2026)
    persistence.persist_meteor_shower_events(db_session, events)

    result = persistence.persist_meteor_shower_events(db_session, events)

    assert result == SaveResult(0, 0, ())
    assert db_session.query(AstronomicalEvent).count() == 9


def test_one_changed_value_counts_one_update(db_session):
    events = make_events(2026, 2026)
    persistence.persist_meteor_shower_events(db_session, events)
    changed = [e.model_copy(update={"zhr": e.zhr + 1}) if e.shower_code == "PER" else e for e in events]

    result = persistence.persist_meteor_shower_events(db_session, changed)

    assert (result.inserted, result.updated, result.new_event_ids) == (0, 1, ())
    detail = db_session.query(MeteorShowerDetail).filter_by(shower_code="PER").one()
    assert detail.zhr == 101


def test_new_event_ids_only_for_new_events(db_session):
    persistence.persist_meteor_shower_events(db_session, make_events(2026, 2026))

    result = persistence.persist_meteor_shower_events(db_session, make_events(2026, 2027))

    assert result.inserted == 9 and result.updated == 0
    ids = {row.id for row in db_session.query(AstronomicalEvent).filter(
        AstronomicalEvent.external_id.like("%-2027"))}
    assert set(result.new_event_ids) == ids


def test_empty_list(db_session):
    assert persistence.persist_meteor_shower_events(db_session, []) == SaveResult()


def test_read_by_year_ordered_and_roundtrip(db_session):
    events = make_events(2025, 2027)
    persistence.persist_meteor_shower_events(db_session, events)

    read = persistence.get_meteor_shower_events_from_db(db_session, 2026)

    assert len(read) == 9
    assert [e.peak_at for e in read] == sorted(e.peak_at for e in read)
    expected = sorted((e for e in events if e.event_date.year == 2026), key=lambda e: e.peak_at)
    assert read == expected
    # Quadrantidele apar doar in anul maximului lor
    qua = [e for e in read if e.shower_code == "QUA"]
    assert len(qua) == 1 and qua[0].peak_at.year == 2026
    assert qua[0].activity_start == date(2025, 12, 28)


def test_read_other_year_is_empty(db_session):
    persistence.persist_meteor_shower_events(db_session, make_events(2026, 2026))
    assert persistence.get_meteor_shower_events_from_db(db_session, 2030) == []


def test_only_event_tables_are_written(db_session, engine):
    persistence.persist_meteor_shower_events(db_session, make_events(2026, 2026))
    with engine.connect() as conn:
        for table in inspect(engine).get_table_names():
            count = conn.execute(text(f'SELECT COUNT(*) FROM "{table}"')).scalar()
            if table in ("astronomical_events", "meteor_shower_details"):
                assert count == 9
            else:
                assert count == 0, table


COMPETING_EVENT = ("INSERT INTO astronomical_events (event_type, external_id, name, source, start_date) "
                   "VALUES ('METEOR_SHOWER', 'IMO-QUA-2026', 'Quadrantids 2026', "
                   "'IMO Meteor Shower Calendar', '2026-01-03 00:00:00')")


# QUA are cel mai devreme maximul, deci e primul eveniment salvat
def before_first_write(db, engine, sql):
    # simuleaza "cealalta cerere": inainte de primul flush insereaza acelasi rand
    def competing_request(session, flush_context, instances):
        with engine.begin() as conn:
            conn.execute(text(sql))

    event.listen(db, "before_flush", competing_request, once=True)


def test_conflict_is_real_without_retry(db_session, engine):
    before_first_write(db_session, engine, COMPETING_EVENT)
    with pytest.raises(IntegrityError):
        persistence._persist_meteor_shower_events_once(db_session, make_events(2026, 2026))


def test_concurrent_insert_of_same_event_is_handled(db_session, engine):
    before_first_write(db_session, engine, COMPETING_EVENT)

    result = persistence.persist_meteor_shower_events(db_session, make_events(2026, 2026))

    # evenimentul QUA (primul salvat) inserat de "cealalta cerere" este completat cu detaliile
    assert (result.inserted, result.updated) == (8, 1)
    assert db_session.query(AstronomicalEvent).count() == 9
    assert db_session.query(MeteorShowerDetail).count() == 9
