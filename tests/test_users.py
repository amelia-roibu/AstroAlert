# utilizatorii locali: creati la prima cerere autentificata, identificati doar prin oid

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import create_engine, event, func, select, text
from sqlalchemy.orm import sessionmaker

from app.database.connection import Base
from app.models import User
from app.services.users import get_or_create_user
from auth_helpers import OID, OTHER_OID

EMAIL = "ana@example.com"


@pytest.fixture
def engine(tmp_path):
    test_engine = create_engine(f"sqlite:///{tmp_path / 'users.db'}")
    Base.metadata.create_all(bind=test_engine)
    yield test_engine
    test_engine.dispose()


@pytest.fixture
def session_factory(engine):
    return sessionmaker(bind=engine, autoflush=False, autocommit=False)


@pytest.fixture
def db_session(session_factory):
    with session_factory() as db:
        yield db


def saved_users(session_factory) -> list[tuple]:
    # dintr-o sesiune noua, deci doar ce a fost salvat cu commit
    with session_factory() as db:
        return [tuple(row) for row in db.execute(select(User.entra_object_id, User.email).order_by(User.id))]


@pytest.mark.parametrize("email", [EMAIL, None])
def test_first_request_creates_the_user(db_session, session_factory, email):
    user = get_or_create_user(db_session, OID, email)

    assert (user.entra_object_id, user.email) == (OID, email)
    assert user.id is not None and user.created_at is not None and user.updated_at is not None
    assert saved_users(session_factory) == [(OID, email)]


@pytest.mark.parametrize("email", [EMAIL, None], ids=["same email", "no email"])
def test_unchanged_user_needs_one_select_and_no_write(session_factory, engine, email):
    with session_factory() as db:
        user_id = get_or_create_user(db, OID, EMAIL).id

    statements, commits = [], []
    event.listen(engine, "before_cursor_execute",
                 lambda conn, cursor, statement, params, context, many: statements.append(statement))
    event.listen(engine, "commit", lambda connection: commits.append(1))
    with session_factory() as db:
        user = get_or_create_user(db, OID, email)
        assert (user.id, user.email) == (user_id, EMAIL)

    assert len(statements) == 1 and statements[0].startswith("SELECT")
    assert commits == []


@pytest.mark.parametrize("old", [EMAIL, None])
def test_changed_email_is_saved(session_factory, engine, old):
    with session_factory() as db:
        user_id = get_or_create_user(db, OID, old).id
    with engine.begin() as connection:
        connection.execute(text("UPDATE users SET created_at = '2020-01-01 00:00:00', "
                                "updated_at = '2020-01-01 00:00:00'"))

    with session_factory() as db:
        user = get_or_create_user(db, OID, "new@example.com")
        assert (user.id, user.email) == (user_id, "new@example.com")
        assert user.created_at.year == 2020
        assert user.updated_at.year > 2020
    assert saved_users(session_factory) == [(OID, "new@example.com")]


def test_two_users_may_have_the_same_email(db_session, session_factory):
    # emailul nu este verificat, deci nu leaga niciodata doua identitati
    first = get_or_create_user(db_session, OID, EMAIL)
    second = get_or_create_user(db_session, OTHER_OID, EMAIL)
    assert first.id != second.id
    assert saved_users(session_factory) == [(OID, EMAIL), (OTHER_OID, EMAIL)]


@pytest.mark.parametrize("competing_email", [EMAIL, "old@example.com"])
def test_another_request_creates_the_same_user_first(db_session, session_factory, engine, competing_email):
    def competing_request(session, flush_context, instances):
        with engine.begin() as connection:
            connection.execute(text("INSERT INTO users (entra_object_id, email) VALUES (:oid, :email)"),
                               {"oid": OID, "email": competing_email})

    event.listen(db_session, "before_flush", competing_request, once=True)
    user = get_or_create_user(db_session, OID, EMAIL)

    assert (user.entra_object_id, user.email) == (OID, EMAIL)
    assert saved_users(session_factory) == [(OID, EMAIL)]


def test_simultaneous_first_requests_create_one_user(session_factory):
    threads = 4
    # toate firele au constatat ca utilizatorul lipseste inainte ca vreunul sa scrie
    barrier = threading.Barrier(threads)

    def first_request() -> int:
        with session_factory() as db:
            event.listen(db, "before_flush", lambda session, context, instances: barrier.wait(5), once=True)
            return get_or_create_user(db, OID, EMAIL).id

    with ThreadPoolExecutor(threads) as pool:
        futures = [pool.submit(first_request) for _ in range(threads)]
        ids = {future.result(20) for future in futures}

    assert len(ids) == 1
    with session_factory() as db:
        assert db.scalar(select(func.count()).select_from(User)) == 1
