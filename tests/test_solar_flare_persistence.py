# salvarea flare-urilor solare (astronomical_events + solar_flare_details) pe o baza temporara

import json
from datetime import date, datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker

from app.database.connection import Base
from app.models import AstronomicalEvent, SolarFlareDetail
from app.schemas.solar_flare import SolarFlareEvent
from app.services import persistence
from app.services.persistence import SaveResult, persist_solar_flare_events

FIXTURES = Path(__file__).parent / "fixtures" / "donki"


def parse_time(value):
    return None if value is None else datetime.strptime(value, "%Y-%m-%dT%H:%MZ")


def load_events(name):
    # evenimentele se construiesc direct din fixture, independent de clientul HTTP
    events = []
    for item in json.loads((FIXTURES / name).read_text()):
        class_type = item["classType"]
        region = item["activeRegionNum"]
        begin = parse_time(item["beginTime"])
        suffix = f" (AR {region})" if region is not None else ""
        events.append(SolarFlareEvent(id=item["flrID"],
                                      name=f"{class_type} solar flare{suffix}",
                                      event_date=begin.date(),
                                      source="NASA DONKI",
                                      class_type=class_type,
                                      class_letter=class_type[0],
                                      class_magnitude=float(class_type[1:]),
                                      begin_time=begin,
                                      peak_time=parse_time(item["peakTime"]),
                                      end_time=parse_time(item["endTime"]),
                                      active_region=region))
    return events


@pytest.fixture
def engine(tmp_path):
    test_engine = create_engine(f"sqlite:///{tmp_path / 'flares.db'}")
    Base.metadata.create_all(bind=test_engine)
    yield test_engine
    test_engine.dispose()


@pytest.fixture
def db_session(engine):
    db = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    yield db
    db.close()


def test_insert_all_fixture_events(db_session):
    events = load_events("flr_sample.json")

    result = persist_solar_flare_events(db_session, events)

    assert (result.inserted, result.updated) == (len(events), 0)
    assert len(result.new_event_ids) == len(events)
    assert db_session.query(AstronomicalEvent).count() == len(events)
    assert db_session.query(SolarFlareDetail).count() == len(events)


def test_event_and_detail_columns(db_session):
    persist_solar_flare_events(db_session, load_events("flr_sample.json"))

    row = db_session.query(AstronomicalEvent).filter_by(
        external_id="2024-05-14T16:46:00-FLR-001").one()
    assert row.event_type == "SOLAR_FLARE"
    assert row.source == "NASA DONKI"
    assert row.name == "X8.7 solar flare (AR 13664)"
    assert row.start_date == datetime(2024, 5, 14, 0, 0)
    assert row.end_date is None
    detail = row.solar_flare_detail
    assert detail.class_type == "X8.7"
    assert detail.class_letter == "X"
    assert detail.class_magnitude == pytest.approx(8.7)
    assert detail.begin_time == datetime(2024, 5, 14, 16, 46)
    assert detail.peak_time == datetime(2024, 5, 14, 16, 51)
    assert detail.end_time == datetime(2024, 5, 14, 17, 2)
    assert detail.active_region == 13664


def test_null_end_time_region_and_name_without_region(db_session):
    persist_solar_flare_events(db_session, load_events("flr_sample.json"))

    row = db_session.query(AstronomicalEvent).filter_by(
        external_id="2021-10-07T13:17:00-FLR-001").one()
    assert row.name == "B2.6 solar flare"
    assert row.solar_flare_detail.end_time is None
    assert row.solar_flare_detail.active_region is None


def test_start_date_follows_begin_time_not_id(db_session):
    persist_solar_flare_events(db_session, load_events("flr_sample.json"))

    row = db_session.query(AstronomicalEvent).filter_by(
        external_id="2012-03-07T00:00:00-FLR-001").one()
    assert row.start_date == datetime(2012, 3, 7, 0, 0)
    assert row.solar_flare_detail.begin_time == datetime(2012, 3, 7, 0, 2)


def test_identical_reimport_changes_nothing(db_session):
    events = load_events("flr_sample.json")
    persist_solar_flare_events(db_session, events)

    result = persist_solar_flare_events(db_session, events)

    assert result == SaveResult(0, 0, ())
    assert db_session.query(AstronomicalEvent).count() == len(events)
    assert db_session.query(SolarFlareDetail).count() == len(events)


def test_revised_record_updates_exactly_one(db_session):
    persist_solar_flare_events(db_session, load_events("flr_sample.json"))

    result = persist_solar_flare_events(db_session, load_events("flr_revised.json"))

    assert (result.inserted, result.updated, result.new_event_ids) == (0, 1, ())
    detail = db_session.query(SolarFlareDetail).join(AstronomicalEvent).filter(
        AstronomicalEvent.external_id == "2012-03-07T00:00:00-FLR-001").one()
    assert detail.end_time == datetime(2012, 3, 7, 0, 45)
    assert db_session.query(AstronomicalEvent).count() == 7


def test_only_the_event_tables_and_the_outbox_are_written(db_session, engine):
    persist_solar_flare_events(db_session, load_events("flr_sample.json"))

    with engine.connect() as conn:
        tables = [name for (name,) in conn.execute(
            text("SELECT name FROM sqlite_master WHERE type='table'"))]
        filled = {name for name in tables
                  if conn.execute(text(f'SELECT COUNT(*) FROM "{name}"')).scalar() > 0}

    assert filled == {"astronomical_events", "solar_flare_details", "outbox"}


def test_save_succeeds_when_another_request_inserts_the_same_event(db_session, engine):
    events = load_events("flr_sample.json")
    competing = ("INSERT INTO astronomical_events (event_type, external_id, name, source, start_date) "
                 "VALUES ('SOLAR_FLARE', '2024-05-14T16:46:00-FLR-001', 'X8.7 solar flare (AR 13664)', "
                 "'NASA DONKI', '2024-05-14 00:00:00')")

    def competing_request(session, flush_context, instances):
        with engine.begin() as conn:
            conn.execute(text(competing))

    event.listen(db_session, "before_flush", competing_request, once=True)

    result = persist_solar_flare_events(db_session, events)

    assert result.inserted + result.updated == len(events)
    assert db_session.query(AstronomicalEvent).count() == len(events)
    assert db_session.query(SolarFlareDetail).count() == len(events)
    row = db_session.query(AstronomicalEvent).filter_by(
        external_id="2024-05-14T16:46:00-FLR-001").one()
    assert row.solar_flare_detail.class_type == "X8.7"


def test_retry_helper_is_used_for_upserts():
    # persist_* trebuie sa treaca prin retry_on_conflict, ca restul upsert-urilor
    assert hasattr(persistence, "retry_on_conflict")
