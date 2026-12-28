# linkul de dezabonare: token-ul semnat, endpoint-ul, pagina si drumul complet email -> link -> dezactivare
import base64
import hashlib
import json
import logging
import re
import threading
from datetime import UTC, date, datetime, timedelta

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

import app.main
from app.core import config
from app.database.connection import get_db
from app.mail.sender import EmailConfigurationError
from app.services import persistence
from app.services.reminders import send_reminders
from app.services.unsubscribe import (AUDIENCE, LIFETIME, ExpiredUnsubscribeTokenError, InvalidUnsubscribeTokenError,
                                      check_unsubscribe_configuration, read_token, unsubscribe_link)
from matching_helpers import eclipse
from subscription_helpers import (ANA, BEN, MAX_ID, add, ana, api, engine, rows, sqlite_timeout)  # noqa: F401

URL = "/api/unsubscribe"
CREATED = datetime(2026, 12, 1, 10, 30, 15)
PUBLIC_KEY = "-----BEGIN PUBLIC KEY-----\nMFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAE\n-----END PUBLIC KEY-----"
DONE = {"status": "unsubscribed"}
INVALID, EXPIRED = "This unsubscribe link is not valid", "This unsubscribe link has expired"


def link_token(subscription_id, created_at=CREATED, **values) -> str:
    return unsubscribe_link(subscription_id, created_at, **values).split("#token=")[1]


def signed(key=None, algorithm="HS256", without=(), **claims) -> str:
    values = {"aud": AUDIENCE, "sub": "1", "created_at": CREATED.isoformat(),
              "exp": datetime.now(UTC) + timedelta(days=1), **claims}
    return jwt.encode({name: value for name, value in values.items() if name not in without},
                      config.UNSUBSCRIBE_SECRET if key is None else key, algorithm=algorithm)


def part(value) -> str:
    return base64.urlsafe_b64encode(json.dumps(value).encode()).rstrip(b"=").decode()


@pytest.fixture
def client(engine, monkeypatch):  # noqa: F811
    # fara token de login
    factory = sessionmaker(bind=engine, autoflush=False)

    def override_get_db():
        with factory() as db:
            yield db

    monkeypatch.setitem(app.main.app.dependency_overrides, get_db, override_get_db)
    return TestClient(app.main.app)


@pytest.fixture
def subscribe(add):  # noqa: F811
    return lambda user=ANA, event_type="ECLIPSE", **values: add(user, event_type, **{"created_at": CREATED,
                                                                                    **values})[0]


# ---------- token-ul ----------

def test_the_link_carries_only_the_subscription_and_an_expiry_date(monkeypatch):
    monkeypatch.setattr(config, "UNSUBSCRIBE_URL", "https://astroalert.example/unsubscribe?lang=en")
    now = datetime(2026, 12, 28, 12, tzinfo=UTC)

    link = unsubscribe_link(42, CREATED, now)

    # dupa "#", deci nu ajunge la server la deschiderea paginii
    base, token = link.split("#token=")
    assert base == "https://astroalert.example/unsubscribe?lang=en"
    claims = jwt.decode(token, options={"verify_signature": False})
    assert claims == {"aud": AUDIENCE, "sub": "42", "created_at": "2026-12-01T10:30:15",
                      "exp": int((now + timedelta(days=90)).timestamp())}
    assert re.fullmatch(r"[\w.-]+", token)


@pytest.mark.parametrize("created_at", [CREATED, CREATED.replace(microsecond=123456)])
def test_a_valid_token_is_read_back(created_at):
    assert read_token(link_token(MAX_ID, created_at)) == (MAX_ID, created_at)


def test_the_token_expires_after_90_days():
    now = datetime.now(UTC)
    assert LIFETIME == timedelta(days=90)
    assert read_token(link_token(1, now=now - LIFETIME + timedelta(minutes=1)))
    with pytest.raises(ExpiredUnsubscribeTokenError):
        read_token(link_token(1, now=now - LIFETIME - timedelta(seconds=1)))


def tampered() -> str:
    # continut schimbat, semnatura veche
    header, _, signature = link_token(1).split(".")
    return f"{header}.{part({'aud': AUDIENCE, 'sub': '2', 'created_at': CREATED.isoformat(), 'exp': 9999999999})}.{signature}"


INVALID_TOKENS = {
    "tampered": tampered,
    "other key": lambda: signed(key="another-secret-another-secret-another"),
    "expired and other key": lambda: signed(key="another-secret-another-secret-another", exp=1),
    "unsigned": lambda: f"{part({'alg': 'none', 'typ': 'JWT'})}.{link_token(1).split('.')[1]}.",
    "other purpose": lambda: signed(aud="astroalert-api"),
    "no purpose": lambda: signed(without=["aud"]),
    "no expiry": lambda: signed(without=["exp"]),
    "no subscription": lambda: signed(without=["sub"]),
    "no creation time": lambda: signed(without=["created_at"]),
    "text id": lambda: signed(sub="1 OR 1=1"),
    "zero id": lambda: signed(sub="0"),
    "arabic digits": lambda: signed(sub="\u0661"),
    "huge id": lambda: signed(sub=str(MAX_ID + 1)),
    "bad creation time": lambda: signed(created_at="yesterday"),
    "numeric creation time": lambda: signed(created_at=5),
    "empty": lambda: "",
    "text": lambda: "not a token",
    "nested header": lambda: base64.urlsafe_b64encode(b"[" * 1400).decode().rstrip("=") + ".e30.x",
    "not ascii": lambda: "ă.ă.ă",
}


@pytest.mark.parametrize("name", INVALID_TOKENS)
def test_an_invalid_token_is_refused_and_changes_nothing(client, subscribe, rows, caplog, name):  # noqa: F811
    subscribe()
    subscribe(BEN)
    token = INVALID_TOKENS[name]()

    with caplog.at_level(logging.DEBUG):
        response = client.post(URL, json={"token": token})

    assert (response.status_code, response.json()) == (400, {"detail": INVALID})
    assert [row["is_active"] for row in rows()] == [True, True]
    assert not token or token not in caplog.text
    with pytest.raises(InvalidUnsubscribeTokenError):
        read_token(token)


@pytest.mark.parametrize("algorithm", ["HS384", "HS512"])
def test_only_hs256_is_accepted_even_with_the_right_key(monkeypatch, algorithm):
    monkeypatch.setattr(config, "UNSUBSCRIBE_SECRET", "k" * 64)
    assert read_token(signed()) == (1, CREATED)
    with pytest.raises(InvalidUnsubscribeTokenError):
        read_token(signed(algorithm=algorithm))


# ---------- endpoint-ul ----------

def test_the_link_deactivates_only_its_subscription(client, subscribe, rows):  # noqa: F811
    first, second, other = subscribe(), subscribe(), subscribe(BEN)

    response = client.post(URL, json={"token": link_token(second)})

    assert (response.status_code, response.json()) == (200, DONE)
    assert {row["id"]: row["is_active"] for row in rows()} == {first: True, second: False, other: True}


def test_using_the_link_twice_is_harmless(client, subscribe, rows):  # noqa: F811
    token = link_token(subscribe())
    assert client.post(URL, json={"token": token}).json() == DONE
    after_first = rows()

    response = client.post(URL, json={"token": token})

    assert (response.status_code, response.json()) == (200, DONE)
    # nici updated_at nu se schimba
    assert rows() == after_first


def test_simultaneous_requests_are_harmless(client, subscribe, rows):  # noqa: F811
    token, barrier, answers = link_token(subscribe()), threading.Barrier(4), []

    def work():
        barrier.wait()
        answers.append(client.post(URL, json={"token": token}).status_code)

    threads = [threading.Thread(target=work) for _ in range(4)]
    [thread.start() for thread in threads]
    [thread.join(30) for thread in threads]

    assert answers == [200] * 4
    assert [row["is_active"] for row in rows()] == [False]


def test_an_expired_token_is_refused(client, subscribe, rows):  # noqa: F811
    token = link_token(subscribe(), now=datetime.now(UTC) - LIFETIME - timedelta(days=1))

    response = client.post(URL, json={"token": token})

    assert (response.status_code, response.json()) == (410, {"detail": EXPIRED})
    assert rows()[0]["is_active"] is True


def test_a_deleted_subscription_gives_the_same_answer(client, ana, subscribe):  # noqa: F811
    subscription_id = subscribe()
    assert ana.delete(f"/api/subscriptions/{subscription_id}").status_code == 204

    assert client.post(URL, json={"token": link_token(subscription_id)}).json() == DONE


def test_an_old_link_does_not_deactivate_a_new_subscription_with_the_same_id(client, ana, subscribe, rows):  # noqa: F811
    old = subscribe()
    token = link_token(old)
    ana.delete(f"/api/subscriptions/{old}")
    # SQLite refoloseste id-ul, aici pentru alt utilizator
    assert subscribe(BEN, created_at=CREATED + timedelta(seconds=1)) == old

    assert client.post(URL, json={"token": token}).json() == DONE

    assert rows()[0]["is_active"] is True


def test_a_reactivated_subscription_can_be_deactivated_again(client, ana, rows):  # noqa: F811
    # creat prin API: created_at vine din SQLite, fara microsecunde
    created = ana.post("/api/subscriptions", json={"event_type": "NEO"}).json()
    token = link_token(created["id"], datetime.fromisoformat(created["created_at"]))

    for _ in range(2):
        client.post(URL, json={"token": token})
        assert rows()[0]["is_active"] is False
        assert ana.patch(f"/api/subscriptions/{created['id']}", json={"is_active": True}).status_code == 200


@pytest.mark.parametrize("body", [{}, {"token": None}, {"token": 5}, {"token": "SECRET" * 400}, ["SECRET"],
                                  {"token": "SECRET", "extra": 1}])
def test_a_wrong_body_is_refused_without_repeating_it(client, body):
    response = client.post(URL, json=body)
    assert (response.status_code, response.json()) == (422, {"detail": "Invalid request body"})


def test_a_body_that_is_not_json_is_refused(client):
    assert client.post(URL, content=b"token=SECRET").status_code == 422


@pytest.mark.parametrize("secret", [None, "too-short", "x" * 31, PUBLIC_KEY])
def test_without_a_usable_secret_the_endpoint_answers_503(client, subscribe, rows, monkeypatch, caplog,  # noqa: F811
                                                          secret):
    token = link_token(subscribe())
    monkeypatch.setattr(config, "UNSUBSCRIBE_SECRET", secret)

    response = client.post(URL, json={"token": token})

    assert (response.status_code, response.json()) == (503, {"detail": "Unsubscribing is not available"})
    assert rows()[0]["is_active"] is True
    assert "UNSUBSCRIBE_SECRET" in caplog.text
    assert secret is None or secret not in caplog.text


def test_a_database_error_gives_500_without_details(client, engine, subscribe, caplog):  # noqa: F811
    token = link_token(subscribe())
    with engine.begin() as connection:
        connection.execute(text("ALTER TABLE subscriptions RENAME TO broken"))

    response = client.post(URL, json={"token": token})

    assert (response.status_code, response.json()) == (500, {"detail": "Could not deactivate the subscription"})
    assert "no such table" in caplog.text
    assert token not in caplog.text and "[parameters:" not in caplog.text


# ---------- configurarea ----------

@pytest.mark.parametrize("name, value", [
    ("UNSUBSCRIBE_SECRET", None), ("UNSUBSCRIBE_SECRET", "x" * 31),
    # o cheie publica nu este un secret, iar PyJWT o refuza
    ("UNSUBSCRIBE_SECRET", PUBLIC_KEY),
    ("UNSUBSCRIBE_URL", "https://astroalert.example/#/unsubscribe"), ("UNSUBSCRIBE_URL", "https://astroalert.example/#"),
    ("UNSUBSCRIBE_URL", "http://127.0.0.1:99999/unsubscribe"), ("UNSUBSCRIBE_URL", "http://127.0.0.1:port/x"),
    ("UNSUBSCRIBE_URL", "http://127.0.0.1:0/x"), ("UNSUBSCRIBE_URL", "/unsubscribe")])
def test_a_wrong_configuration_is_reported_without_the_secret(monkeypatch, name, value):
    monkeypatch.setattr(config, name, value)
    with pytest.raises(EmailConfigurationError, match="(?i)" + name) as error:
        check_unsubscribe_configuration()
    assert name == "UNSUBSCRIBE_URL" or not value or value not in str(error.value)


def test_a_secret_of_32_bytes_is_enough(monkeypatch):
    monkeypatch.setattr(config, "UNSUBSCRIBE_SECRET", "x" * 32)
    check_unsubscribe_configuration()


# ---------- pagina ----------

def test_opening_the_page_changes_nothing_and_allows_only_its_own_code(client, subscribe, rows):  # noqa: F811
    token = link_token(subscribe())

    # unele programe pot trimite si token-ul ca parametru; pagina il ignora
    response = client.get("/unsubscribe", params={"token": token})

    assert response.status_code == 200
    assert response.headers["content-type"] == "text/html; charset=utf-8"
    assert token not in response.text
    assert rows()[0]["is_active"] is True
    policy = response.headers["content-security-policy"]
    assert "default-src 'none'" in policy and "frame-ancestors 'none'" in policy and "unsafe" not in policy
    for tag, directive in (("script", "script-src"), ("style", "style-src")):
        content, = re.findall(f"<{tag}>(.*?)</{tag}>", response.text, re.DOTALL)
        digest = base64.b64encode(hashlib.sha256(content.encode()).digest()).decode()
        assert f"{directive} 'sha256-{digest}'" in policy
    assert response.headers["referrer-policy"] == "no-referrer"
    # alt link in acelasi tab: pagina se reincarca, altfel ar folosi token-ul primului
    # (comportamentul real se verifica in browser; aici doar ca linia nu dispare)
    assert 'addEventListener("hashchange", () => location.reload());' in response.text


# ---------- drumul complet ----------

def test_the_link_from_an_email_stops_the_next_emails(client, engine, subscribe, rows):  # noqa: F811
    stopped, kept = subscribe(), subscribe(BEN)
    factory = sessionmaker(bind=engine, autoflush=False)
    with factory() as db:
        persistence.persist_eclipse_events(db, [eclipse(id=f"E{day}", event_date=date(2027, 2, day))
                                                for day in (6, 7)])
    sent = []

    class Sender:
        def check(self):
            pass

        def send(self, message):
            sent.append(message)

    send_reminders(factory, Sender(), date(2027, 1, 30))
    links = {message.recipient: re.search(r"^Unsubscribe: (\S+)$", message.text, re.MULTILINE)[1] for message in sent}
    assert len(set(links.values())) == 2
    assert client.post(URL, json={"token": links["ana@example.com"].split("#token=")[1]}).status_code == 200
    sent.clear()

    send_reminders(factory, Sender(), date(2027, 1, 31))

    assert [message.recipient for message in sent] == ["ben@example.com"]
    assert {row["id"]: row["is_active"] for row in rows()} == {stopped: False, kept: True}
