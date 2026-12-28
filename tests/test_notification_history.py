# GET /api/me/notifications: doar notificarile proprii, cele mai noi primele, paginate
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import insert, select, text
from sqlalchemy.orm import sessionmaker

import app.main
from app.database.connection import Base
from app.mail.sender import LocalFileSender
from app.services import persistence
from matching_helpers import EVENTS, neo
from subscription_helpers import (ADMIN, ANA, BEN, CLAIMS, MAX_ID, add, ana, api, engine,  # noqa: F401
                                  sqlite_timeout)

URL = "/api/me/notifications"
SENT_AT = datetime(2026, 12, 10, 8, 30)
PERSIST = {"NEO": persistence.persist_neo_events, "ECLIPSE": persistence.persist_eclipse_events,
           "METEOR_SHOWER": persistence.persist_meteor_shower_events,
           "SOLAR_FLARE": persistence.persist_solar_flare_events, "CME": persistence.persist_cme_events}


@pytest.fixture
def save(engine):  # noqa: F811
    def _save(kind, *events) -> list[int]:
        with sessionmaker(bind=engine)() as db:
            return list(PERSIST[kind](db, list(events)).new_event_ids)
    return _save


@pytest.fixture
def notify(engine):  # noqa: F811
    # randuri scrise direct, ca de notifier
    def _notify(subscription_id, event_id, status="sent", created_at=SENT_AT, sent_at=None) -> int:
        with engine.begin() as connection:
            return connection.execute(insert(Base.metadata.tables["notifications"]).values(
                subscription_id=subscription_id, event_id=event_id, status=status, created_at=created_at,
                sent_at=sent_at)).inserted_primary_key[0]
    return _notify


@pytest.fixture
def snapshot(engine):  # noqa: F811
    # continutul complet al bazei
    def read() -> dict:
        with engine.connect() as connection:
            return {name: connection.execute(select(table)).all() for name, table in Base.metadata.tables.items()}
    return read


def ids(response) -> list[int]:
    assert response.status_code == 200, response.text
    return [item["id"] for item in response.json()["notifications"]]


# ---------- continutul ----------

@pytest.mark.parametrize("event_type", EVENTS)
def test_a_notification_has_exactly_the_documented_fields(ana, add, save, notify, event_type):  # noqa: F811
    event, kind = EVENTS[event_type]
    [subscription_id], [event_id] = add(ANA, kind), save(kind, event)
    notification_id = notify(subscription_id, event_id, sent_at=SENT_AT + timedelta(seconds=2))

    assert ana.get(URL).json() == {
        "total_notifications": 1, "limit": 50, "offset": 0,
        "notifications": [{"id": notification_id, "subscription_id": subscription_id, "status": "sent",
                           "created_at": "2026-12-10T08:30:00", "sent_at": "2026-12-10T08:30:02",
                           "event": {"event_type": event_type, "name": event.name,
                                     "event_date": event.event_date.isoformat()}}]}


def test_every_status_is_listed(ana, add, save, notify):  # noqa: F811
    [subscription_id], events = add(), save("NEO", neo(1), neo(2), neo(3))
    for event_id, status in zip(events, ["sent", "failed", "pending"]):
        notify(subscription_id, event_id, status, sent_at=SENT_AT if status == "sent" else None)

    body = ana.get(URL).json()

    assert [(item["status"], item["sent_at"]) for item in body["notifications"]] == [
        ("pending", None), ("failed", None), ("sent", "2026-12-10T08:30:00")]
    assert body["total_notifications"] == 3


def test_openapi_documents_the_statuses():
    assert {"200", "401", "422", "503"} <= app.main.app.openapi()["paths"][URL]["get"]["responses"].keys()


def test_pending_is_not_documented_as_an_unsent_email():
    schema = app.main.app.openapi()["components"]["schemas"]["NotificationResponse"]
    assert "pending: the result was not recorded, so the email may or may not have been sent" in str(schema)


def test_the_event_has_its_current_values(ana, add, save, notify):  # noqa: F811
    [subscription_id], [event_id] = add(), save("NEO", neo())
    notify(subscription_id, event_id)
    save("NEO", neo(name="Renamed"))
    assert ana.get(URL).json()["notifications"][0]["event"]["name"] == "Renamed"


# ---------- ordinea si paginarea ----------

def test_newest_first_then_by_id(ana, add, save, notify):  # noqa: F811
    [subscription_id], events = add(), save("NEO", *[neo(number) for number in range(1, 5)])
    old = notify(subscription_id, events[0], created_at=SENT_AT)
    newest = notify(subscription_id, events[1], created_at=SENT_AT + timedelta(days=1))
    # cu acelasi moment: id-ul mai mare este mai nou; ordinea nu este cea a inserarii
    oldest = notify(subscription_id, events[2], created_at=SENT_AT - timedelta(days=1))
    same = notify(subscription_id, events[3], created_at=SENT_AT)

    assert ids(ana.get(URL)) == [newest, same, old, oldest]


def test_pages_cover_everything_once(ana, add, save, notify):  # noqa: F811
    [subscription_id], events = add(), save("NEO", *[neo(number) for number in range(1, 8)])
    # toate in aceeasi secunda
    expected = [notify(subscription_id, event_id) for event_id in events][::-1]

    pages = [ana.get(URL, params={"limit": 3, "offset": offset}) for offset in (0, 3, 6, 9)]

    assert [ids(page) for page in pages] == [expected[:3], expected[3:6], expected[6:], []]
    assert [(page.json()["total_notifications"], page.json()["limit"], page.json()["offset"]) for page in pages] == [
        (7, 3, 0), (7, 3, 3), (7, 3, 6), (7, 3, 9)]


def test_the_default_page_has_50_and_the_largest_200(ana, add, save, notify):  # noqa: F811
    [subscription_id], events = add(), save("NEO", *[neo(number) for number in range(1, 202)])
    for event_id in events:
        notify(subscription_id, event_id)

    assert len(ids(ana.get(URL))) == 50
    assert len(ids(ana.get(URL, params={"limit": 200}))) == 200
    assert ana.get(URL).json()["total_notifications"] == 201


def test_no_notifications(ana):  # noqa: F811
    assert ana.get(URL).json() == {"total_notifications": 0, "limit": 50, "offset": 0, "notifications": []}


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 201}, {"limit": "x"}, {"offset": -1},
                                    {"offset": MAX_ID + 1}, {"offset": 1.5}])
def test_invalid_paging_is_refused(ana, params):  # noqa: F811
    assert ana.get(URL, params=params).status_code == 422


def test_the_largest_offset_is_accepted(ana):  # noqa: F811
    assert ids(ana.get(URL, params={"offset": MAX_ID})) == []


# ---------- ownership ----------

def test_each_user_sees_and_counts_only_their_own(api, add, save, notify):  # noqa: F811
    events = save("NEO", neo(1), neo(2), neo(3))
    [first], [second], [ben] = add(ANA), add(ANA), add(BEN)
    own = [notify(first, events[0]), notify(second, events[0])]
    foreign = [notify(ben, event_id) for event_id in events]

    for user, expected in ((ANA, own), (BEN, foreign), (ADMIN, [])):
        response = api(user).get(URL)
        assert ids(response) == expected[::-1]
        assert response.json()["total_notifications"] == len(expected)
    # nici cu parametri care nu exista
    assert ids(api(ANA).get(URL, params={"user_id": BEN})) == own[::-1]


def test_no_email_address_is_returned(api, add, save, notify):  # noqa: F811
    [subscription_id], [event_id] = add(), save("NEO", neo())
    notify(subscription_id, event_id)
    text_ = api(ANA).get(URL).text
    assert "@" not in text_ and CLAIMS[ANA]["oid"] not in text_


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer junk"}])
def test_a_token_is_required(api, headers):  # noqa: F811
    api()
    response = TestClient(app.main.app).get(URL, headers=headers)
    assert response.status_code == 401
    assert "notifications" not in response.json()


# ---------- abonamente inactive si sterse ----------

def test_a_deactivated_subscription_keeps_its_history_and_a_deleted_one_does_not(ana, add, save, notify):  # noqa: F811
    [event_id] = save("NEO", neo())
    [inactive], [deleted] = add(), add()
    kept = notify(inactive, event_id)
    notify(deleted, event_id)
    assert ana.patch(f"/api/subscriptions/{inactive}", json={"is_active": False}).status_code == 200
    assert ana.delete(f"/api/subscriptions/{deleted}").status_code == 204

    response = ana.get(URL)

    assert (ids(response), response.json()["total_notifications"]) == ([kept], 1)


def test_a_reused_subscription_id_does_not_bring_back_the_history(api, add, save, notify):  # noqa: F811
    [event_id], [subscription_id] = save("NEO", neo()), add(ANA)
    notify(subscription_id, event_id)
    api(ANA).delete(f"/api/subscriptions/{subscription_id}")
    assert add(BEN) == [subscription_id]

    assert ids(api(BEN).get(URL)) == ids(api(ANA).get(URL)) == []


# ---------- doar citire si erori ----------

def test_reading_changes_nothing(ana, add, save, notify, snapshot, monkeypatch):  # noqa: F811
    def forbidden(*args, **kwargs):
        raise AssertionError("the history must not send emails")

    monkeypatch.setattr(LocalFileSender, "send", forbidden)
    [subscription_id], [event_id] = add(), save("NEO", neo())
    notify(subscription_id, event_id, "pending")
    before = snapshot()
    assert ana.get(URL).json() == ana.get(URL).json()
    assert snapshot() == before


# numararea nu citeste evenimentele, pagina da: sunt verificate ambele interogari
@pytest.mark.parametrize("table", ["notifications", "astronomical_events"])
def test_a_database_error_gives_500_without_details(ana, engine, caplog, table):  # noqa: F811
    with engine.begin() as connection:
        connection.execute(text(f"ALTER TABLE {table} RENAME TO broken"))

    response = ana.get(URL)

    assert (response.status_code, response.json()) == (500, {"detail": "Could not retrieve the notifications"})
    assert "no such table" in caplog.text
    assert "[SQL parameters hidden" in caplog.text and "[parameters:" not in caplog.text
