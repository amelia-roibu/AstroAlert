from pathlib import Path

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from sqlalchemy import create_engine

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
