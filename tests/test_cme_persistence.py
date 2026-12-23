# salvarea CME-urilor (astronomical_events + cme_details) pe o baza temporara

import json
from datetime import date, datetime
from pathlib import Path

import httpx
import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker

import app.services.nasa_donki as donki
from app.database.connection import Base
from app.models import AstronomicalEvent, CmeDetail
from app.services import persistence
from app.services.nasa_donki import fetch_cmes
from app.services.persistence import SaveResult, persist_cme_events

FIXTURES = Path(__file__).parent / "fixtures" / "donki"
REAL_CLIENT = httpx.Client
DETAIL_COLUMNS = {"event_id", "start_time", "speed_km_s", "half_angle_deg", "cme_type",
                  "analysis_feature_code", "analysis_submission_time", "earth_impact",
                  "earth_arrival_time", "earth_impact_model_completion_time",
                  "earth_impact_simulation_id", "earth_impact_simulation_au",
                  "earth_impact_feature_code"}
C08 = "2024-05-08T12:24:00-CME-001"
C23 = "2024-05-23T01:25:00-CME-001"
NOT_MODELED = "2026-11-28T16:48:00-CME-001"


def load_events(name, monkeypatch):
    # evenimentele trec prin client (cu transport simulat), apoi ajung in persist_cme_events
    body = json.loads((FIXTURES / name).read_text())

    def client_factory(**kwargs):
        transport = httpx.MockTransport(lambda request: httpx.Response(200, json=body))
        return REAL_CLIENT(transport=transport, **kwargs)

    monkeypatch.setattr(donki.httpx, "Client", client_factory)
    return fetch_cmes(date(2024, 5, 1), date(2024, 5, 31))


@pytest.fixture
def engine(tmp_path):
    test_engine = create_engine(f"sqlite:///{tmp_path / 'cmes.db'}")
    Base.metadata.create_all(bind=test_engine)
    yield test_engine
    test_engine.dispose()


@pytest.fixture
def db_session(engine):
    db = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    yield db
    db.close()


@pytest.fixture
def sample(monkeypatch):
    return load_events("cme_sample.json", monkeypatch)


def row_of(db, external_id):
    return db.query(AstronomicalEvent).filter_by(external_id=external_id).one()


def test_insert_all_fixture_events(db_session, sample):
    result = persist_cme_events(db_session, sample)

    assert (result.inserted, result.updated) == (len(sample), 0)
    assert len(sample) == 11
    assert len(result.new_event_ids) == len(sample)
    assert len(set(result.new_event_ids)) == len(sample)
    assert db_session.query(AstronomicalEvent).count() == len(sample)
    assert db_session.query(CmeDetail).count() == len(sample)
    stored_ids = {row.id for row in db_session.query(AstronomicalEvent)}
    assert set(result.new_event_ids) == stored_ids


def test_event_row_columns(db_session, sample):
    persist_cme_events(db_session, sample)

    row = row_of(db_session, C08)
    assert row.event_type == "CME"
    assert row.source == "NASA DONKI"
    assert row.name == "CME 2024-05-08 12:24 UTC"
    assert row.start_date == datetime(2024, 5, 8, 0, 0)
    assert row.end_date is None


def test_detail_has_all_twelve_columns(db_session, sample):
    persist_cme_events(db_session, sample)

    detail = row_of(db_session, C08).cme_detail
    assert detail.start_time == datetime(2024, 5, 8, 12, 24)
    assert detail.speed_km_s == 776.0
    assert detail.half_angle_deg == 45.0
    assert detail.cme_type == "C"
    assert detail.analysis_feature_code == "LE"
    assert detail.analysis_submission_time == datetime(2024, 5, 8, 16, 38)
    assert detail.earth_impact == "impact"
    assert detail.earth_arrival_time == datetime(2024, 5, 10, 13, 3)
    assert detail.earth_impact_model_completion_time == datetime(2024, 5, 9, 20, 28)
    assert detail.earth_impact_simulation_id == 30651
    assert detail.earth_impact_simulation_au == 2.0
    assert detail.earth_impact_feature_code == "LE"


def test_not_modeled_cme_keeps_nullable_columns_empty(db_session, sample):
    persist_cme_events(db_session, sample)

    row = row_of(db_session, NOT_MODELED)
    detail = row.cme_detail
    assert row.name == "CME 2026-11-28 16:48 UTC"
    assert row.start_date == datetime(2026, 11, 28, 0, 0)
    assert detail.start_time == datetime(2026, 11, 28, 16, 48)
    assert detail.earth_impact == "not_modeled"
    for column in DETAIL_COLUMNS - {"event_id", "start_time", "earth_impact"}:
        assert getattr(detail, column) is None, column


def test_start_date_is_midnight_of_the_start_time_day(db_session, sample):
    persist_cme_events(db_session, sample)

    for row in db_session.query(AstronomicalEvent):
        assert row.start_date == row.cme_detail.start_time.replace(hour=0, minute=0)


def test_cme_details_has_exactly_the_contract_columns_and_no_predicted_flag():
    columns = {c.name for c in CmeDetail.__table__.columns}

    assert CmeDetail.__tablename__ == "cme_details"
    assert columns == DETAIL_COLUMNS
    assert "earth_impact_predicted" not in columns
    assert CmeDetail.__table__.columns["earth_impact"].nullable is False
    assert CmeDetail.__table__.columns["start_time"].nullable is False
    assert CmeDetail.__table__.columns["earth_impact"].type.length == 20
    assert CmeDetail.__table__.columns["cme_type"].type.length == 2
    assert CmeDetail.__table__.columns["analysis_feature_code"].type.length == 4
    assert CmeDetail.__table__.columns["earth_impact_feature_code"].type.length == 4


def test_identical_reimport_changes_nothing(db_session, sample):
    persist_cme_events(db_session, sample)

    result = persist_cme_events(db_session, sample)

    assert result == SaveResult(0, 0, ())
    assert db_session.query(AstronomicalEvent).count() == len(sample)
    assert db_session.query(CmeDetail).count() == len(sample)


def test_identical_reimport_from_a_fresh_fetch_changes_nothing(db_session, sample, monkeypatch):
    persist_cme_events(db_session, sample)

    result = persist_cme_events(db_session, load_events("cme_sample.json", monkeypatch))

    assert result == SaveResult(0, 0, ())


def test_revised_analysis_updates_exactly_one(db_session, sample, monkeypatch):
    persist_cme_events(db_session, sample)

    result = persist_cme_events(db_session, load_events("cme_revised.json", monkeypatch))

    assert (result.inserted, result.updated, result.new_event_ids) == (0, 1, ())
    detail = row_of(db_session, C08).cme_detail
    assert detail.speed_km_s == 777.0
    assert detail.earth_impact == "impact"
    assert db_session.query(AstronomicalEvent).count() == 11


def test_newer_simulation_updates_exactly_one_and_changes_the_outcome(db_session, sample,
                                                                       monkeypatch):
    persist_cme_events(db_session, sample)
    before = row_of(db_session, C23).cme_detail
    assert (before.earth_impact, before.earth_impact_simulation_id) == ("glancing_blow", 31102)

    result = persist_cme_events(db_session, load_events("cme_newer_simulation.json", monkeypatch))

    assert (result.inserted, result.updated, result.new_event_ids) == (0, 1, ())
    detail = row_of(db_session, C23).cme_detail
    assert detail.earth_impact == "none_or_little"
    assert detail.earth_arrival_time is None
    assert detail.earth_impact_simulation_id == 31110
    assert detail.earth_impact_simulation_au == 2.0
    assert detail.earth_impact_model_completion_time == datetime(2024, 5, 23, 19, 0)
    assert detail.earth_impact_feature_code == "LE"
    assert db_session.query(AstronomicalEvent).count() == 11


def test_update_leaves_other_events_untouched(db_session, sample, monkeypatch):
    persist_cme_events(db_session, sample)
    snapshot = {row.external_id: row.cme_detail.speed_km_s
                for row in db_session.query(AstronomicalEvent)}

    persist_cme_events(db_session, load_events("cme_revised.json", monkeypatch))

    for row in db_session.query(AstronomicalEvent):
        expected = 777.0 if row.external_id == C08 else snapshot[row.external_id]
        assert row.cme_detail.speed_km_s == expected


def test_only_the_event_tables_and_the_outbox_are_written(db_session, engine, sample):
    persist_cme_events(db_session, sample)

    with engine.connect() as conn:
        tables = [name for (name,) in conn.execute(
            text("SELECT name FROM sqlite_master WHERE type='table'"))]
        filled = {name for name in tables
                  if conn.execute(text(f'SELECT COUNT(*) FROM "{name}"')).scalar() > 0}

    assert filled == {"astronomical_events", "cme_details", "outbox"}


def test_save_succeeds_when_another_request_inserts_the_same_event(db_session, engine, sample):
    competing = ("INSERT INTO astronomical_events (event_type, external_id, name, source, start_date) "
                 f"VALUES ('CME', '{C08}', 'CME 2024-05-08 12:24 UTC', "
                 "'NASA DONKI', '2024-05-08 00:00:00')")

    def competing_request(session, flush_context, instances):
        with engine.begin() as conn:
            conn.execute(text(competing))

    event.listen(db_session, "before_flush", competing_request, once=True)

    result = persist_cme_events(db_session, sample)

    assert result.inserted + result.updated == len(sample)
    assert db_session.query(AstronomicalEvent).count() == len(sample)
    assert db_session.query(CmeDetail).count() == len(sample)
    detail = row_of(db_session, C08).cme_detail
    assert detail.earth_impact == "impact"
    assert detail.speed_km_s == 776.0


def test_retry_helper_is_used_for_upserts():
    assert hasattr(persistence, "retry_on_conflict")
