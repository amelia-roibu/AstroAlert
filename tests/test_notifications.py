# notificarile la aparitie, pe o baza temporara: outbox -> notifications -> email
import logging
import threading
from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import event, func, select, text, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

import app.services.notifications as notifications
import app.worker as worker_module
from app.core import config
from app.mail.sender import EmailSendError
from app.models import AstronomicalEvent, Notification, OutboxMessage, User
from app.services import persistence
from app.services.notifications import OutboxResult, process_outbox
from app.services.unsubscribe import read_token
from app.worker import Worker
from matching_helpers import FULL_CME, cme, eclipse, flare, neo
from subscription_helpers import ANA, BEN, add, ana, api, engine, sqlite_timeout  # noqa: F401  fixtures

# evenimentele din matching_helpers sunt din 2026-12-05
NOW = datetime(2026, 12, 5, 12)
BEFORE, APPEARED = NOW - timedelta(days=1), NOW - timedelta(minutes=5)
PERSIST = {"NeoEvent": persistence.persist_neo_events, "SolarFlareEvent": persistence.persist_solar_flare_events,
           "CmeEvent": persistence.persist_cme_events}


class FakeSender:
    def __init__(self, failing=()):
        self.sent, self.failing = [], failing

    def check(self):
        pass

    def send(self, message):
        if message.recipient in self.failing:
            raise EmailSendError("the server refused the email")
        self.sent.append(message)

    @property
    def recipients(self):
        return [message.recipient for message in self.sent]


@pytest.fixture
def clock(monkeypatch):
    def set_time(moment):
        monkeypatch.setattr(notifications, "utc_now", lambda: moment)
    set_time(NOW)
    return set_time


@pytest.fixture
def factory(engine, clock):  # noqa: F811
    return sessionmaker(bind=engine, autoflush=False, autocommit=False)


@pytest.fixture
def appear(factory):
    # evenimentul este salvat prin codul real de import; doar ora mesajului este fixata
    def _appear(item, at=APPEARED) -> int:
        with factory() as db:
            event_id, = PERSIST[type(item).__name__](db, [item]).new_event_ids
            db.execute(update(OutboxMessage).where(OutboxMessage.event_id == event_id).values(created_at=at))
            db.commit()
            return event_id
    return _appear


@pytest.fixture
def subscribe(add):  # noqa: F811
    def _subscribe(user=ANA, event_type="NEO", **values) -> int:
        return add(user, event_type, **{"created_at": BEFORE, **values})[0]
    return _subscribe


@pytest.fixture
def saved(factory):
    def _saved():
        with factory() as db:
            return [(row.subscription_id, row.event_id, row.status, row.sent_at)
                    for row in db.scalars(select(Notification).order_by(Notification.id))]
    return _saved


@pytest.fixture
def waiting(factory):
    def _waiting():
        with factory() as db:
            return db.scalar(select(func.count()).select_from(OutboxMessage)
                             .where(OutboxMessage.processed_at.is_(None)))
    return _waiting


# ---------- trimiterea ----------

@pytest.mark.parametrize("item, event_type, subject", [
    (neo(), "NEO", "Asteroid close approach: Asteroid 1 on 2026-12-05"),
    (flare(), "SOLAR_FLARE", "Solar flare: class M1.5 on 2026-12-05"),
    (FULL_CME, "CME", "Coronal mass ejection on 2026-12-05 01:00 UTC")])
def test_a_new_event_is_emailed_to_its_subscriber(factory, appear, subscribe, saved, waiting, monkeypatch,
                                                  item, event_type, subject):
    monkeypatch.setattr(config, "UNSUBSCRIBE_URL", "https://astroalert.example/unsubscribe")
    subscription_id, event_id, sender = subscribe(event_type=event_type), appear(item), FakeSender()

    assert process_outbox(factory, sender) == OutboxResult(sent=1)

    email, = sender.sent
    assert (email.recipient, email.subject) == ("ana@example.com", subject)
    link, token = email.text.split("Unsubscribe: ")[1].removesuffix("\n").split("#token=")
    assert link == "https://astroalert.example/unsubscribe"
    # linkul este al acestui abonament
    assert read_token(token) == (subscription_id, BEFORE)
    assert saved() == [(subscription_id, event_id, "sent", NOW)]
    with factory() as db:
        assert db.scalar(select(OutboxMessage.processed_at)) == NOW


def test_only_matching_active_on_appearance_subscriptions_are_notified(factory, appear, subscribe, saved):
    matching = subscribe(max_distance_km=2_000_000.0)
    subscribe(max_distance_km=500_000.0)
    subscribe(is_active=False)
    subscribe(event_type="CME")
    subscribe(trigger="reminder")
    also_matching = subscribe(BEN)
    appear(neo())
    sender = FakeSender()

    process_outbox(factory, sender)

    assert sender.recipients == ["ana@example.com", "ben@example.com"]
    assert [row[0] for row in saved()] == [matching, also_matching]


@pytest.mark.parametrize("created_at, emails", [(APPEARED - timedelta(seconds=1), 1), (APPEARED, 0),
                                                (APPEARED + timedelta(seconds=1), 0)])
def test_events_older_than_the_subscription_are_not_emailed(factory, appear, subscribe, saved, waiting,
                                                            created_at, emails):
    subscribe(created_at=created_at)
    appear(neo())
    sender = FakeSender()

    process_outbox(factory, sender)

    assert (len(sender.sent), len(saved()), waiting()) == (emails, emails, 0)


def test_the_email_uses_the_current_values(factory, appear, subscribe):
    subscribe()
    appear(neo())
    with factory() as db:
        persistence.persist_neo_events(db, [neo(miss_distance_km=777_000.0)])
    sender = FakeSender()

    process_outbox(factory, sender)

    assert "Miss distance: 777,000 km" in sender.sent[0].text


# ---------- cel mult un email ----------

def reopen(factory):
    # acelasi mesaj, livrat inca o data
    with factory() as db:
        db.execute(update(OutboxMessage).values(processed_at=None))
        db.commit()


def test_the_same_message_twice_sends_one_email(factory, appear, subscribe, saved, waiting):
    subscribe()
    appear(neo())
    sender = FakeSender()

    process_outbox(factory, sender)
    assert process_outbox(factory, sender) == OutboxResult()
    reopen(factory)
    assert process_outbox(factory, sender) == OutboxResult()

    assert (len(sender.sent), len(saved()), waiting()) == (1, 1, 0)


def test_the_row_is_saved_before_the_email_is_sent(factory, appear, subscribe, saved):
    subscribe()
    appear(neo())
    seen = []

    class Watcher(FakeSender):
        def send(self, message):
            # alta conexiune: se vede doar ce s-a salvat definitiv
            seen.extend(row[2:] for row in saved())

    process_outbox(factory, Watcher())

    assert seen == [("pending", None)]


def test_a_crash_while_sending_never_sends_again_and_does_not_lose_the_others(factory, appear, subscribe, saved,
                                                                              waiting):
    first, second = subscribe(), subscribe(BEN)
    appear(neo())

    class Crash(FakeSender):
        def send(self, message):
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        process_outbox(factory, Crash())
    assert waiting() == 1

    sender = FakeSender()
    process_outbox(factory, sender)

    # nu se stie daca primul email a plecat, deci ramane pending
    assert sender.recipients == ["ben@example.com"]
    assert [(row[0], row[2]) for row in saved()] == [(first, "pending"), (second, "sent")]
    assert waiting() == 0


def test_two_workers_send_one_email(factory, appear, subscribe, saved):
    subscribe()
    subscribe(BEN)
    appear(neo())
    sender, barrier, errors = FakeSender(), threading.Barrier(2), []

    def work():
        barrier.wait()
        try:
            process_outbox(factory, sender)
        except Exception as error:
            errors.append(error)

    threads = [threading.Thread(target=work) for _ in range(2)]
    [thread.start() for thread in threads]
    [thread.join(30) for thread in threads]

    assert errors == []
    assert sorted(sender.recipients) == ["ana@example.com", "ben@example.com"]
    assert [row[2] for row in saved()] == ["sent", "sent"]


# ---------- erori ----------

@pytest.mark.parametrize("no_address", [False, True])
def test_a_failed_email_does_not_block_the_others(factory, appear, subscribe, saved, waiting, caplog, no_address):
    subscribe()
    subscribe(BEN)
    appear(neo())
    if no_address:
        with factory() as db:
            db.execute(update(User).where(User.id == ANA).values(email=None))
            db.commit()
    sender = FakeSender(failing=("ana@example.com",))

    with caplog.at_level(logging.INFO):
        assert process_outbox(factory, sender) == OutboxResult(sent=1, failed=1)

    assert sender.recipients == ["ben@example.com"]
    assert [row[2:] for row in saved()] == [("failed", None), ("sent", NOW)]
    assert waiting() == 0
    # nu se reincearca
    reopen(factory)
    assert process_outbox(factory, sender) == OutboxResult()
    assert "example.com" not in caplog.text


@pytest.mark.parametrize("damage", ["DELETE FROM neo_approaches",
                                    "UPDATE astronomical_events SET event_type = 'COMET'"])
def test_a_damaged_event_is_closed_and_the_next_one_is_sent(factory, appear, subscribe, waiting, caplog, damage):
    subscribe()
    damaged = appear(neo())
    with factory() as db:
        db.execute(text(damage))
        db.commit()
    appear(neo(2))
    sender = FakeSender()

    process_outbox(factory, sender)

    assert ["Asteroid 2" in email.subject for email in sender.sent] == [True]
    assert waiting() == 0
    assert str(damaged) in caplog.text


def test_an_event_without_an_email_template_is_closed(factory, subscribe, waiting):
    # eclipsele au reamintiri, nu mesaje in outbox
    with factory() as db:
        event_id, = persistence.persist_eclipse_events(db, [eclipse()]).new_event_ids
        db.add(OutboxMessage(event_id=event_id, event_type="SOLAR_ECLIPSE"))
        db.commit()

    assert process_outbox(factory, FakeSender()) == OutboxResult()
    assert waiting() == 0


def test_an_unexpected_error_keeps_the_message_and_continues(factory, appear, subscribe, waiting, monkeypatch, caplog):
    subscribe()
    broken = appear(neo())
    appear(neo(2))
    real = notifications.find_matching_subscriptions

    def failing(db, event_id):
        if event_id == broken:
            raise RuntimeError("unexpected")
        return real(db, event_id)

    monkeypatch.setattr(notifications, "find_matching_subscriptions", failing)
    sender = FakeSender()

    process_outbox(factory, sender)

    assert (len(sender.sent), waiting()) == (1, 1)
    assert "unexpected" in caplog.text


def test_a_database_error_stops_the_processing(factory, appear, subscribe, waiting, monkeypatch):
    subscribe()
    appear(neo())
    appear(neo(2))
    calls = []

    def failing(db, event_id):
        calls.append(event_id)
        raise OperationalError("SELECT", {}, Exception("database is locked"))

    monkeypatch.setattr(notifications, "find_matching_subscriptions", failing)

    with pytest.raises(OperationalError):
        process_outbox(factory, FakeSender())
    assert (len(calls), waiting()) == (1, 2)


def test_a_subscription_deleted_meanwhile_is_skipped(factory, engine, appear, subscribe, saved, waiting):  # noqa: F811
    subscribe()
    subscribe(BEN)
    appear(neo())

    def delete_first(session, context, instances):
        with engine.begin() as connection:
            connection.execute(text("DELETE FROM subscriptions WHERE user_id = 1"))

    class DeletingSession(factory.class_):
        pass

    event.listen(DeletingSession, "before_flush", delete_first, once=True)
    sender = FakeSender()

    process_outbox(sessionmaker(bind=engine, class_=DeletingSession, autoflush=False), sender)

    assert (sender.recipients, len(saved()), waiting()) == (["ben@example.com"], 1, 0)


@pytest.mark.parametrize("change", [
    "UPDATE subscriptions SET is_active = 0 WHERE user_id = 2",
    # abonament sters, iar id-ul lui refolosit de alt utilizator
    "UPDATE subscriptions SET user_id = 3 WHERE user_id = 2",
    "UPDATE subscriptions SET created_at = '2026-12-05 11:59:00.000000' WHERE user_id = 2"])
def test_a_subscription_changed_while_others_are_emailed_is_skipped(factory, engine, appear, subscribe,  # noqa: F811
                                                                    saved, change):
    first = subscribe()
    subscribe(BEN)
    appear(neo())

    class ChangingSender(FakeSender):
        def send(self, message):
            super().send(message)
            with engine.begin() as connection:
                connection.execute(text(change))

    sender = ChangingSender()
    process_outbox(factory, sender)

    assert sender.recipients == ["ana@example.com"]
    assert [row[0] for row in saved()] == [first]


def test_a_message_closed_by_another_worker_is_skipped(factory, engine, appear, subscribe, saved):  # noqa: F811
    subscribe()
    appear(neo())
    second = appear(neo(2))

    class OtherWorker(FakeSender):
        def send(self, message):
            super().send(message)
            with engine.begin() as connection:
                connection.execute(update(OutboxMessage).where(OutboxMessage.event_id == second)
                                   .values(processed_at=NOW))

    assert process_outbox(factory, OtherWorker()) == OutboxResult(sent=1)
    assert len(saved()) == 1


def test_the_summary_is_logged_even_if_the_database_fails_later(factory, appear, monkeypatch, caplog):
    appear(neo(event_date=date(2026, 12, 4)))
    appear(neo(2))

    def failing(db, event_id):
        raise OperationalError("SELECT", {}, Exception("database is locked"))

    monkeypatch.setattr(notifications, "find_matching_subscriptions", failing)

    with caplog.at_level(logging.INFO), pytest.raises(OperationalError):
        process_outbox(factory, FakeSender())
    assert "1 old messages closed" in caplog.text


# ---------- mesaje vechi ----------

@pytest.mark.parametrize("item, event_type, now, sent", [
    (neo(), "NEO", datetime(2026, 12, 5, 23, 59), 1),
    (neo(), "NEO", datetime(2026, 12, 6), 0),
    (flare(), "SOLAR_FLARE", datetime(2026, 12, 8, 1), 1),
    (flare(), "SOLAR_FLARE", datetime(2026, 12, 8, 1, 0, 1), 0),
    (cme(), "CME", datetime(2026, 12, 8, 1), 1),
    (cme(), "CME", datetime(2026, 12, 8, 1, 0, 1), 0),
])
def test_old_events_are_closed_without_an_email(factory, clock, appear, subscribe, saved, waiting, caplog,
                                                item, event_type, now, sent):
    subscribe(event_type=event_type)
    appear(item)
    clock(now)
    sender = FakeSender()

    with caplog.at_level(logging.INFO):
        result = process_outbox(factory, sender)

    assert result == OutboxResult(sent=sent, expired=1 - sent)
    assert (len(sender.sent), len(saved()), waiting()) == (sent, sent, 0)
    assert f"{1 - sent} old messages closed" in caplog.text
    # un mesaj inchis nu mai este citit
    assert process_outbox(factory, sender) == OutboxResult()


# ---------- CME: asteptarea simularii ----------

@pytest.mark.parametrize("state", ["not_modeled", "incomplete"])
@pytest.mark.parametrize("now, sent", [(datetime(2026, 12, 6, 0, 59, 59), 0), (datetime(2026, 12, 6, 1), 1)])
def test_a_cme_without_a_simulation_waits_24_hours(factory, clock, appear, subscribe, waiting, state, now, sent):
    subscribe(event_type="CME")
    appear(cme().model_copy(update={"earth_impact": state}))
    clock(now)

    assert process_outbox(factory, FakeSender()) == OutboxResult(sent=sent)
    assert waiting() == 1 - sent


@pytest.mark.parametrize("state", ["none_or_little", "minor_impact", "glancing_blow", "impact"])
def test_a_cme_is_sent_as_soon_as_the_simulation_is_complete(factory, appear, subscribe, waiting, state):
    subscribe(event_type="CME", min_cme_speed_km_s=500.0)
    appear(cme(speed_km_s=None))
    sender = FakeSender()
    assert process_outbox(factory, sender) == OutboxResult()

    # viteza si efectul apar la un import ulterior
    with factory() as db:
        persistence.persist_cme_events(db, [cme().model_copy(update={"earth_impact": state})])

    assert process_outbox(factory, sender) == OutboxResult(sent=1)
    assert "Speed: 800 km/s" in sender.sent[0].text
    assert waiting() == 0


def test_a_waiting_cme_does_not_block_newer_messages(factory, appear, subscribe, waiting):
    subscribe(event_type="CME")
    subscribe()
    appear(cme())
    appear(neo())
    sender = FakeSender()

    process_outbox(factory, sender)

    assert ("Asteroid" in sender.sent[0].subject, len(sender.sent), waiting()) == (True, 1, 1)


# ---------- worker si stergerea abonamentului ----------

def test_the_worker_sends_the_notifications(factory, appear, subscribe, saved, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "EMAIL_OUTPUT_DIR", tmp_path / "emails")
    monkeypatch.setattr(worker_module, "JOBS", {})
    monkeypatch.setattr(worker_module, "SCHEDULES", {})
    subscribe()
    appear(neo())

    Worker(factory).poll()

    assert len(list((tmp_path / "emails").glob("*.eml"))) == 1
    assert [row[2] for row in saved()] == ["sent"]


@pytest.mark.parametrize("name, value, logged", [("EMAIL_SENDER", "acs", "EMAIL_SENDER"),
                                                 ("EMAIL_FROM", "nobody", "EMAIL_FROM"),
                                                 ("UNSUBSCRIBE_URL", "127.0.0.1:8000/unsubscribe", "unsubscribe_url"),
                                                 ("UNSUBSCRIBE_SECRET", None, "UNSUBSCRIBE_SECRET")])
def test_a_wrong_email_configuration_keeps_the_messages(factory, appear, subscribe, saved, waiting, monkeypatch,
                                                        caplog, name, value, logged):
    # altfel toate alertele ar ramane failed, deci pierdute si dupa corectarea valorii
    monkeypatch.setattr(config, name, value)
    subscribe()
    appear(neo())

    Worker(factory).send_notifications()

    assert (saved(), waiting()) == ([], 1)
    assert logged in caplog.text
    # mesajul se repeta la 30 s, deci fara traceback
    assert "Traceback" not in caplog.text


def test_a_missing_secret_is_not_reported_when_there_is_nothing_to_send(factory, monkeypatch, caplog):
    monkeypatch.setattr(config, "UNSUBSCRIBE_SECRET", None)

    Worker(factory).send_notifications()

    assert caplog.text == ""


def test_no_message_is_started_after_stopping(factory, appear, subscribe, waiting):
    subscribe()
    appear(neo())
    appear(neo(2))
    worker = Worker(factory)

    class StopAfterFirst(FakeSender):
        def send(self, message):
            super().send(message)
            worker.stopping.set()

    sender = StopAfterFirst()
    process_outbox(factory, sender, worker.stopping.is_set)
    worker.send_notifications()

    assert (len(sender.sent), waiting()) == (1, 1)


def test_deleting_a_subscription_deletes_only_its_notifications(factory, ana, appear, subscribe, saved):  # noqa: F811
    first, second = subscribe(), subscribe()
    event_id = appear(neo())
    process_outbox(factory, FakeSender())

    assert ana.delete(f"/api/subscriptions/{second}").status_code == 204

    assert [row[0] for row in saved()] == [first]
    with factory() as db:
        assert db.get(AstronomicalEvent, event_id) is not None

    # SQLite refoloseste id-ul: abonamentul nou nu mosteneste notificarile vechi
    assert subscribe() == second
    reopen(factory)
    assert process_outbox(factory, FakeSender()) == OutboxResult(sent=1)


def test_another_user_cannot_delete_the_notifications(factory, api, appear, subscribe, saved):  # noqa: F811
    subscription_id = subscribe()
    appear(neo())
    process_outbox(factory, FakeSender())

    assert api(BEN).delete(f"/api/subscriptions/{subscription_id}").status_code == 404
    assert len(saved()) == 1
