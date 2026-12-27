from pathlib import Path

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from sqlalchemy import create_engine, text

import app.database.connection as connection
import app.models  # noqa: F401  inregistreaza toate modelele in Base.metadata
from app.database.connection import Base

PROJECT_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def fresh_database_url(tmp_path, monkeypatch):
    # migrations/env.py citeste DATABASE_URL din app.database.connection,
    # asa ca il redirectionam catre o baza noua si goala
    database_url = f"sqlite:///{(tmp_path / 'migrations.db').as_posix()}"
    monkeypatch.setattr(connection, "DATABASE_URL", database_url)
    return database_url


def alembic_config() -> Config:
    # fara alembic.ini, ca env.py sa nu reconfigureze logging-ul pytest
    config = Config()
    config.set_main_option("script_location", str(PROJECT_ROOT / "migrations"))
    return config


def schema_differences(database_url: str) -> list:
    engine = create_engine(database_url)
    try:
        with engine.connect() as conn:
            context = MigrationContext.configure(conn, opts={"compare_type": True})
            return compare_metadata(context, Base.metadata)
    finally:
        engine.dispose()


def test_migrations_build_the_schema_of_the_models(fresh_database_url):
    # pica daca o migrare deja aplicata a fost modificata sau
    # daca modelele s-au schimbat fara o migrare noua
    command.upgrade(alembic_config(), "head")

    assert schema_differences(fresh_database_url) == []


def test_migrations_can_be_reverted_and_reapplied(fresh_database_url):
    config = alembic_config()

    command.upgrade(config, "head")
    command.downgrade(config, "base")
    command.upgrade(config, "head")

    assert schema_differences(fresh_database_url) == []


def event_sources(database_url: str) -> dict[str, str]:
    engine = create_engine(database_url)
    try:
        with engine.connect() as conn:
            rows = conn.execute(text("SELECT external_id, source FROM astronomical_events"))
            return {external_id: source for external_id, source in rows}
    finally:
        engine.dispose()


def test_eclipse_source_rename_migration(fresh_database_url):
    config = alembic_config()
    command.upgrade(config, "9ddcac899927")

    # date salvate inainte de migrare, cu vechiul nume al sursei
    engine = create_engine(fresh_database_url)
    try:
        with engine.begin() as conn:
            for external_id, event_type in [("NASA-SOLAR-2024-04-08", "SOLAR_ECLIPSE"),
                                            ("NASA-LUNAR-2024-03-25", "LUNAR_ECLIPSE"),
                                            ("12345:1", "NEO")]:
                conn.execute(text("INSERT INTO astronomical_events "
                                  "(event_type, external_id, name, source, start_date) "
                                  "VALUES (:event_type, :external_id, 'test', 'NASA', '2024-01-01')"),
                             {"event_type": event_type, "external_id": external_id})
    finally:
        engine.dispose()

    command.upgrade(config, "6eb682c24ded")

    assert event_sources(fresh_database_url) == {"NASA-SOLAR-2024-04-08": "NASA Eclipse Web Site",
                                                 "NASA-LUNAR-2024-03-25": "NASA Eclipse Web Site",
                                                 "12345:1": "NASA"}  # doar eclipsele sunt redenumite

    command.downgrade(config, "9ddcac899927")

    assert set(event_sources(fresh_database_url).values()) == {"NASA"}


def test_neows_removal_migration(fresh_database_url):
    config = alembic_config()
    command.upgrade(config, "adf9879f79de")

    engine = create_engine(fresh_database_url)
    tables = ("outbox", "neo_approaches", "astronomical_events", "asteroids")
    try:
        with engine.begin() as conn:
            # 1 = doar din NeoWs; 2 = NeoWs, dar asteroidul are si o apropiere din alta sursa (3); 4 = CME
            conn.execute(text("INSERT INTO asteroids (id, nasa_id, name, is_potentially_hazardous) "
                              "VALUES (1, 'a', 'a', 0), (2, 'b', 'b', 0)"))
            for event_id, event_type, source, asteroid in [(1, "NEO", "NASA NeoWs", 1), (2, "NEO", "NASA NeoWs", 2),
                                                           (3, "NEO", "NASA JPL CAD", 2), (4, "CME", "NASA DONKI", None)]:
                conn.execute(text("INSERT INTO astronomical_events (id, event_type, external_id, name, source, start_date) "
                                  "VALUES (:id, :type, :id, 'test', :source, '2026-12-27')"),
                             {"id": event_id, "type": event_type, "source": source})
                conn.execute(text("INSERT INTO outbox (event_id, event_type) VALUES (:id, :type)"),
                             {"id": event_id, "type": event_type})
                if asteroid:
                    conn.execute(text("INSERT INTO neo_approaches (event_id, asteroid_id, miss_distance_km, "
                                      "relative_velocity_km_h, orbiting_body) VALUES (:id, :asteroid, 1, 1, 'Earth')"),
                                 {"id": event_id, "asteroid": asteroid})

        command.upgrade(config, "b7c41d2e9a60")

        with engine.connect() as conn:
            columns = {"outbox": "event_id", "neo_approaches": "event_id"}
            left = {table: conn.scalars(text(f"SELECT {columns.get(table, 'id')} FROM {table} ORDER BY 1")).all()
                    for table in tables}
            assert conn.execute(text("PRAGMA foreign_key_check")).all() == []
    finally:
        engine.dispose()

    assert left == {"outbox": [3, 4], "neo_approaches": [3], "astronomical_events": [3, 4], "asteroids": [2]}
