# migrarea tabelei subscriptions, pe o baza temporara; schema asteptata vine din contract

import pytest
from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from test_migrations import alembic_config, fresh_database_url, schema_differences  # noqa: F401

PREVIOUS = "d2141f078331"
# revizia este fixata, ca migrarile urmatoare sa nu schimbe testele
REVISION = "adf9879f79de"
# numele, tipul, NULL permis
COLUMNS = {"id": ("INTEGER", False), "user_id": ("INTEGER", False), "event_type": ("VARCHAR(50)", False),
           "trigger": ("VARCHAR(20)", False), "remind_days_before": ("INTEGER", True), "is_active": ("BOOLEAN", False),
           "created_at": ("DATETIME", False), "updated_at": ("DATETIME", False), "hazardous_only": ("BOOLEAN", True),
           "max_distance_km": ("FLOAT", True), "min_diameter_km": ("FLOAT", True), "eclipse_type": ("VARCHAR(20)", True),
           "eclipse_subtype": ("VARCHAR(30)", True), "visibility_region": ("VARCHAR(100)", True),
           "min_magnitude": ("FLOAT", True), "min_zhr": ("INTEGER", True), "min_flare_class": ("VARCHAR(10)", True),
           "min_cme_speed_km_s": ("FLOAT", True)}
INSERT = "INSERT INTO subscriptions (user_id, event_type, \"trigger\", is_active) VALUES (:user, 'NEO', 'on_appearance', 1)"


@pytest.fixture
def migrated(fresh_database_url):
    engine = create_engine(fresh_database_url)
    yield engine
    engine.dispose()


def schema(engine) -> dict:
    # definitia completa a fiecarui tabel si index
    with engine.connect() as connection:
        return {name: sql for name, sql in connection.execute(
            text("SELECT name, sql FROM sqlite_master WHERE name != 'alembic_version'"))}


def test_the_migration_follows_users_and_there_is_one_head():
    script = ScriptDirectory.from_config(alembic_config())
    assert script.get_revision(REVISION).down_revision == PREVIOUS
    assert len(script.get_heads()) == 1


def test_table_columns_foreign_key_and_index(migrated):
    command.upgrade(alembic_config(), REVISION)
    inspector = inspect(migrated)

    assert {c["name"]: (str(c["type"]), c["nullable"]) for c in inspector.get_columns("subscriptions")} == COLUMNS
    assert inspector.get_pk_constraint("subscriptions")["constrained_columns"] == ["id"]
    [key] = inspector.get_foreign_keys("subscriptions")
    assert (key["constrained_columns"], key["referred_table"], key["referred_columns"]) == (["user_id"], "users", ["id"])
    [index] = inspector.get_indexes("subscriptions")
    assert (index["name"], index["column_names"], bool(index["unique"])) == ("ix_subscriptions_user_id", ["user_id"], False)


def test_downgrade_removes_only_this_table_and_users_survive(migrated, fresh_database_url):
    config = alembic_config()
    command.upgrade(config, PREVIOUS)
    before = schema(migrated)
    with migrated.begin() as connection:
        connection.execute(text("INSERT INTO users (id, entra_object_id, email, created_at, updated_at) VALUES "
                                "(7, 'oid-7', 'ana@example.com', '2020-01-01', '2020-01-02'), "
                                "(8, 'oid-8', NULL, '2020-01-03', '2020-01-04')"))

    def users():
        with migrated.connect() as connection:
            return [tuple(row) for row in connection.execute(text("SELECT * FROM users ORDER BY id"))]
    original = users()
    assert len(original) == 2

    command.upgrade(config, REVISION)
    assert set(schema(migrated)) - set(before) == {"subscriptions", "ix_subscriptions_user_id"}
    assert users() == original
    with migrated.begin() as connection:
        connection.execute(text(INSERT), {"user": 7})

    command.downgrade(config, PREVIOUS)
    assert schema(migrated) == before
    assert users() == original

    command.upgrade(config, REVISION)
    assert users() == original
    with migrated.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM subscriptions")).scalar() == 0

    command.upgrade(config, "head")
    assert schema_differences(fresh_database_url) == []


def test_the_owner_must_exist_and_the_dates_are_filled_in(migrated):
    command.upgrade(alembic_config(), REVISION)
    with migrated.begin() as connection:
        connection.execute(text("INSERT INTO users (id, entra_object_id) VALUES (7, 'oid-7')"))
    with migrated.connect() as connection:
        connection.exec_driver_sql("PRAGMA foreign_keys=ON")
        with pytest.raises(IntegrityError, match="FOREIGN KEY"):
            connection.execute(text(INSERT), {"user": 8})
        connection.rollback()
        connection.execute(text(INSERT), {"user": 7})
        created, updated = connection.execute(text("SELECT created_at, updated_at FROM subscriptions")).one()
        assert created is not None and updated is not None
