# reamintirile zilnice, pe o baza temporara si cu ceas fix: evenimente viitoare -> notifications -> email
import logging
import threading
from datetime import date, datetime, time, timedelta

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

import app.services.reminders as reminders
import app.worker as worker_module
from app.core import config
from app.mail.sender import EmailSendError
from app.models import Notification, OutboxMessage
from app.services import persistence
from app.services.meteor_dataset import load_meteor_dataset
from app.services.meteor_showers import generate_occurrences, to_meteor_shower_event
from app.services.notifications import SendResult
from app.services.reminders import send_reminders
from app.services.unsubscribe import read_token
from app.worker import Worker
from matching_helpers import eclipse, neo, shower
from subscription_helpers import ANA, BEN, add, ana, api, engine, sqlite_timeout  # noqa: F401  fixtures

# eclipsa inelara de Soare din 2027-02-06 (catalogul NASA 2021-2030)
SOLAR = eclipse(id="NASA-SOLAR-2027-02-06", event_date=date(2027, 2, 6), eclipse_subtype="annular",
                greatest_eclipse_td=time(16, 0, 47), magnitude=0.928, visibility_regions="Africa, Antarctica")
LUNAR = eclipse(eclipse_type="lunar", id="NASA-LUNAR-2027-02-06", event_date=date(2027, 2, 6))
SHOWER = shower(event_date=date(2027, 2, 6), peak_at=datetime(2027, 2, 6, 23, 59))
WEEK_BEFORE = date(2027, 1, 30)
PERSIST = {"EclipseEvent": persistence.persist_eclipse_events,
           "MeteorShowerEvent": persistence.persist_meteor_shower_events, "NeoEvent": persistence.persist_neo_events}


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
def factory(engine):  # noqa: F811
    return sessionmaker(bind=engine, autoflush=False, autocommit=False)


@pytest.fixture
def save(factory):
    # prin codul real de import
    def _save(*items) -> list[int]:
        with factory() as db:
            return [id_ for item in items for id_ in PERSIST[type(item).__name__](db, [item]).new_event_ids]
    return _save


@pytest.fixture
def subscribe(add):  # noqa: F811
    return lambda user=ANA, event_type="ECLIPSE", **values: add(user, event_type, **values)[0]


@pytest.fixture
def saved(factory):
    def _saved():
        with factory() as db:
            return [(row.subscription_id, row.event_id, row.status)
                    for row in db.scalars(select(Notification).order_by(Notification.id))]
    return _saved


# ---------- ce se trimite ----------

@pytest.mark.parametrize("item, event_type, subject", [
    (SOLAR, "ECLIPSE", "Reminder: annular solar eclipse on 2027-02-06"),
    (LUNAR, "ECLIPSE", "Reminder: total lunar eclipse on 2027-02-06"),
    (SHOWER, "METEOR_SHOWER", "Reminder: Shower 1 2026 meteor shower, maximum on 2027-02-06")])
def test_a_reminder_is_sent(factory, save, subscribe, saved, monkeypatch, item, event_type, subject):
    monkeypatch.setattr(config, "UNSUBSCRIBE_URL", "https://astroalert.example/unsubscribe")
    created = datetime(2026, 12, 1, 10)
    subscription_id = subscribe(event_type=event_type, created_at=created)
    (event_id,), sender = save(item), FakeSender()

    assert send_reminders(factory, sender, WEEK_BEFORE) == SendResult(sent=1)

    email, = sender.sent
    assert (email.recipient, email.subject) == ("ana@example.com", subject)
    link, token = email.text.split("Unsubscribe: ")[1].removesuffix("\n").split("#token=")
    assert link == "https://astroalert.example/unsubscribe"
    # linkul este al acestui abonament
    assert read_token(token) == (subscription_id, created)
    assert saved() == [(subscription_id, event_id, "sent")]
    with factory() as db:
        assert db.scalar(select(Notification.sent_at)) is not None
        # reamintirile nu trec prin outbox
        assert db.scalar(select(func.count()).select_from(OutboxMessage)) == 0


@pytest.mark.parametrize("days", [1, 7, 60])
def test_the_reminder_is_sent_exactly_n_calendar_days_before(factory, save, subscribe, days):
    subscribe(remind_days_before=days)
    save(SOLAR)
    sent_on = []
    for offset in range(-2, 65):
        today = SOLAR.event_date - timedelta(days=offset)
        # fiecare zi pornita fara istoric, ca ziua gresita sa nu fie ascunsa de constrangerea unica
        with factory() as db:
            db.execute(text("DELETE FROM notifications"))
            db.commit()
        if send_reminders(factory, FakeSender(), today).sent:
            sent_on.append(offset)

    assert sent_on == [days]


def test_days_are_counted_across_a_leap_day_and_a_year_end(factory, save, subscribe):
    subscribe(remind_days_before=2)
    save(eclipse(id="A", event_date=date(2028, 3, 1)), eclipse(id="B", event_date=date(2028, 1, 1)))
    sender = FakeSender()

    assert send_reminders(factory, sender, date(2028, 2, 28)).sent == 1
    assert send_reminders(factory, sender, date(2027, 12, 30)).sent == 1


def test_real_showers_are_reminded_by_the_utc_day_of_the_maximum(factory, save, subscribe):
    # Quadrantidele 2027: maxim pe 2027-01-04 la 03:22 UTC, desi activitatea incepe in decembrie
    dataset = load_meteor_dataset()
    quadrantids, = [item for item in (to_meteor_shower_event(occurrence, dataset.source.edition)
                                      for occurrence in generate_occurrences(dataset.showers, 2027, 2027))
                    if item.shower_code == "QUA"]
    assert quadrantids.event_date == date(2027, 1, 4) and quadrantids.activity_start.year == 2026
    subscribe(event_type="METEOR_SHOWER")
    save(quadrantids)
    sender = FakeSender()

    assert send_reminders(factory, sender, date(2026, 12, 27)).sent == 0
    assert send_reminders(factory, sender, date(2026, 12, 28)).sent == 1
    assert "2027-01-04 03:22 UTC" in sender.sent[0].text


def test_only_matching_active_reminders_with_this_interval_are_sent(factory, save, subscribe, saved):
    matching = subscribe(eclipse_type="solar", eclipse_subtype="annular", visibility_region="africa",
                         min_magnitude=0.9)
    subscribe(eclipse_type="lunar")
    subscribe(min_magnitude=0.95)
    subscribe(is_active=False)
    subscribe(remind_days_before=8)
    subscribe(event_type="METEOR_SHOWER")
    subscribe(event_type="NEO")
    also_matching = subscribe(BEN)
    save(SOLAR, neo(event_date=SOLAR.event_date, close_approach_date=SOLAR.event_date))
    sender = FakeSender()

    send_reminders(factory, sender, WEEK_BEFORE)

    assert sender.recipients == ["ana@example.com", "ben@example.com"]
    assert [row[0] for row in saved()] == [matching, also_matching]


def test_different_intervals_find_different_events(factory, save, subscribe, saved):
    weekly, monthly = subscribe(), subscribe(remind_days_before=30)
    near, far = save(SOLAR, eclipse(id="far", event_date=WEEK_BEFORE + timedelta(days=30)))

    send_reminders(factory, FakeSender(), WEEK_BEFORE)

    assert [row[:2] for row in saved()] == [(weekly, near), (monthly, far)]


def test_a_subscription_created_after_its_reminder_date_gets_nothing(factory, save, ana, saved):  # noqa: F811
    save(SOLAR)
    body = {"event_type": "ECLIPSE", "remind_days_before": 7}
    # creat prin API cu 6 zile inainte de eclipsa: data reamintirii a trecut
    assert ana.post("/api/subscriptions", json=body).status_code == 201

    for days in range(6, -2, -1):
        assert send_reminders(factory, FakeSender(), SOLAR.event_date - timedelta(days=days)) == SendResult()
    assert saved() == []


def test_a_moved_event_uses_its_current_date(factory, save, subscribe):
    # doar la ploile de meteoriti: id-ul unei eclipse contine data ei
    subscribe(event_type="METEOR_SHOWER")
    save(SHOWER)
    save(SHOWER.model_copy(update={"event_date": date(2027, 2, 7)}))
    sender = FakeSender()

    assert send_reminders(factory, sender, WEEK_BEFORE).sent == 0
    assert send_reminders(factory, sender, WEEK_BEFORE + timedelta(days=1)).sent == 1


# ---------- cel mult un email ----------

def test_running_twice_in_a_day_sends_nothing_new(factory, save, subscribe, saved):
    subscribe()
    subscribe(BEN)
    save(SOLAR)
    sender = FakeSender()

    assert send_reminders(factory, sender, WEEK_BEFORE) == SendResult(sent=2)
    before = saved()
    assert send_reminders(factory, sender, WEEK_BEFORE) == SendResult()

    assert (len(sender.sent), saved()) == (2, before)


def test_a_shorter_interval_after_the_reminder_does_not_send_another(factory, save, ana, subscribe):  # noqa: F811
    subscription_id = subscribe()
    save(SOLAR)
    sender = FakeSender()
    send_reminders(factory, sender, WEEK_BEFORE)

    assert ana.patch(f"/api/subscriptions/{subscription_id}", json={"remind_days_before": 3}).status_code == 200

    assert send_reminders(factory, sender, SOLAR.event_date - timedelta(days=3)) == SendResult()
    assert len(sender.sent) == 1


def test_the_row_is_saved_before_the_email_is_sent(factory, save, subscribe, saved):
    subscribe()
    save(SOLAR)
    seen = []

    class Watcher(FakeSender):
        def send(self, message):
            seen.extend(row[2] for row in saved())

    send_reminders(factory, Watcher(), WEEK_BEFORE)

    assert seen == ["pending"]


def test_a_crash_while_sending_never_sends_again_and_does_not_lose_the_others(factory, save, subscribe, saved):
    subscribe()
    subscribe(BEN)
    save(SOLAR)

    class Crash(FakeSender):
        def send(self, message):
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        send_reminders(factory, Crash(), WEEK_BEFORE)
    sender = FakeSender()
    send_reminders(factory, sender, WEEK_BEFORE)

    assert sender.recipients == ["ben@example.com"]
    assert [row[2] for row in saved()] == ["pending", "sent"]


def test_two_workers_send_one_email(factory, save, subscribe, saved):
    subscribe()
    subscribe(BEN)
    save(SOLAR)
    sender, barrier, errors = FakeSender(), threading.Barrier(2), []

    def work():
        barrier.wait()
        try:
            send_reminders(factory, sender, WEEK_BEFORE)
        except Exception as error:
            errors.append(error)

    threads = [threading.Thread(target=work) for _ in range(2)]
    [thread.start() for thread in threads]
    [thread.join(30) for thread in threads]

    assert errors == []
    assert sorted(sender.recipients) == ["ana@example.com", "ben@example.com"]
    assert [row[2] for row in saved()] == ["sent", "sent"]


# ---------- erori ----------

def test_a_failed_email_does_not_block_the_others_and_is_not_retried(factory, save, subscribe, saved, caplog):
    subscribe()
    subscribe(BEN)
    save(SOLAR)
    sender = FakeSender(failing=("ana@example.com",))

    with caplog.at_level(logging.INFO):
        assert send_reminders(factory, sender, WEEK_BEFORE) == SendResult(sent=1, failed=1)
    assert send_reminders(factory, FakeSender(), WEEK_BEFORE) == SendResult()

    assert [row[2] for row in saved()] == ["failed", "sent"]
    assert "Reminders: 1 sent, 1 failed" in caplog.text
    assert "example.com" not in caplog.text


def test_a_damaged_event_does_not_block_the_next_one(factory, save, subscribe, caplog):
    subscribe()
    damaged, _ = save(SOLAR, LUNAR)
    with factory() as db:
        db.execute(text("DELETE FROM eclipse_details WHERE event_id = :id"), {"id": damaged})
        db.commit()
    sender = FakeSender()

    assert send_reminders(factory, sender, WEEK_BEFORE) == SendResult(sent=1)
    assert "lunar" in sender.sent[0].subject
    assert f"event {damaged}" in caplog.text


@pytest.mark.parametrize("change", ["UPDATE subscriptions SET is_active = 0 WHERE user_id = 2",
                                    "UPDATE subscriptions SET remind_days_before = 3 WHERE user_id = 2",
                                    # abonament sters, iar id-ul lui refolosit de alt utilizator
                                    "UPDATE subscriptions SET user_id = 3 WHERE user_id = 2",
                                    "DELETE FROM subscriptions WHERE user_id = 2"])
def test_a_subscription_changed_while_others_are_emailed_is_skipped(factory, engine, save, subscribe,  # noqa: F811
                                                                    saved, change):
    first = subscribe()
    subscribe(BEN)
    save(SOLAR)

    class ChangingSender(FakeSender):
        def send(self, message):
            super().send(message)
            with engine.begin() as connection:
                connection.execute(text(change))

    sender = ChangingSender()
    send_reminders(factory, sender, WEEK_BEFORE)

    assert sender.recipients == ["ana@example.com"]
    assert [row[0] for row in saved()] == [first]


# ---------- worker ----------

@pytest.fixture
def worker(factory, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "EMAIL_OUTPUT_DIR", tmp_path / "emails")
    monkeypatch.setattr(worker_module, "JOBS", {})
    monkeypatch.setattr(worker_module, "SCHEDULES", {})
    return Worker(factory)


@pytest.fixture
def clock(monkeypatch):
    def set_time(*moment):
        monkeypatch.setattr(worker_module, "utc_now", lambda: datetime(*moment))
    return set_time


@pytest.fixture
def checks(monkeypatch):
    # zilele pentru care worker-ul chiar a cautat reamintiri
    days, real = [], reminders.send_reminders

    def spy(factory, sender, today, should_stop):
        days.append(today)
        return real(factory, sender, today, should_stop)

    monkeypatch.setattr(worker_module, "send_reminders", spy)
    return days


def test_the_worker_sends_the_reminders_once_per_utc_day(worker, factory, clock, checks, save, subscribe, saved,
                                                         tmp_path):
    subscribe()
    save(SOLAR)
    clock(2027, 1, 29, 23, 59, 59)
    worker.poll()
    worker.poll()
    assert saved() == []

    clock(2027, 1, 30)
    worker.poll()
    clock(2027, 1, 30, 23, 59, 59)
    worker.poll()

    assert checks == [date(2027, 1, 29), date(2027, 1, 30)]
    assert [row[2] for row in saved()] == ["sent"]
    # repornit in aceeasi zi
    Worker(factory).poll()
    assert len(checks) == 3
    assert len(list((tmp_path / "emails").glob("*.eml"))) == 1


def test_a_worker_started_late_in_the_day_still_sends(worker, clock, save, subscribe, saved):
    subscribe()
    save(SOLAR)
    clock(2027, 1, 30, 22)

    worker.poll()

    assert len(saved()) == 1


@pytest.mark.parametrize("name, value", [("EMAIL_SENDER", "acs"), ("EMAIL_FROM", "nobody"),
                                         ("UNSUBSCRIBE_URL", "127.0.0.1:8000/unsubscribe"),
                                         ("UNSUBSCRIBE_SECRET", None)])
def test_a_wrong_configuration_is_tried_again_the_same_day(worker, clock, save, subscribe, saved, monkeypatch,
                                                           caplog, name, value):
    subscribe()
    save(SOLAR)
    clock(2027, 1, 30, 9)
    with monkeypatch.context() as patch:
        patch.setattr(config, name, value)
        worker.poll()
    assert saved() == []
    assert "The reminders could not be sent" in caplog.text
    assert "Traceback" not in caplog.text

    worker.poll()

    assert [row[2] for row in saved()] == ["sent"]


def test_a_missing_secret_is_not_reported_when_nothing_is_due(worker, clock, subscribe, monkeypatch, caplog):
    monkeypatch.setattr(config, "UNSUBSCRIBE_SECRET", None)
    subscribe()
    clock(2027, 1, 30, 9)

    worker.poll()

    assert caplog.text == ""


def test_an_unusable_email_folder_marks_nothing_as_failed(worker, clock, save, subscribe, saved, monkeypatch, tmp_path):
    subscribe()
    save(SOLAR)
    clock(2027, 1, 30, 9)
    (tmp_path / "file").touch()
    with monkeypatch.context() as patch:
        patch.setattr(config, "EMAIL_OUTPUT_DIR", tmp_path / "file")
        worker.poll()
    assert saved() == []

    worker.poll()

    assert [row[2] for row in saved()] == ["sent"]


def test_a_database_error_is_tried_again_the_same_day(worker, clock, save, subscribe, saved, monkeypatch):
    subscribe()
    save(SOLAR, LUNAR)
    clock(2027, 1, 30, 9)
    calls = []

    def locked(db, event_id):
        calls.append(event_id)
        raise OperationalError("SELECT", {}, Exception("database is locked"))

    with monkeypatch.context() as patch:
        patch.setattr(reminders, "find_matching_subscriptions", locked)
        worker.poll()
    # prima eroare a bazei opreste verificarea
    assert (len(calls), saved()) == (1, [])

    worker.poll()

    assert len(saved()) == 2


def test_a_blocked_outbox_does_not_stop_the_reminders(worker, clock, save, subscribe, saved, monkeypatch, caplog):
    def broken(*args):
        raise RuntimeError("outbox failed")

    monkeypatch.setattr(worker_module, "process_outbox", broken)
    subscribe()
    save(SOLAR)
    clock(2027, 1, 30, 9)

    worker.poll()

    assert "outbox failed" in caplog.text
    assert [row[2] for row in saved()] == ["sent"]


def test_no_event_is_started_after_stopping(worker, factory, clock, save, subscribe, saved):
    subscribe()
    save(SOLAR, LUNAR)

    class StopAfterFirst(FakeSender):
        def send(self, message):
            super().send(message)
            worker.stopping.set()

    send_reminders(factory, StopAfterFirst(), WEEK_BEFORE, worker.stopping.is_set)
    clock(2027, 1, 30, 9)
    worker.send_daily_reminders()
    assert len(saved()) == 1

    # la repornire, in aceeasi zi, pleaca si cealalta
    Worker(factory).send_daily_reminders()
    assert len(saved()) == 2
