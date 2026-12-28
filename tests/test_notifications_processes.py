# notificarile cu procese worker reale, separate, pe aceeasi baza SQLite: concurenta si opriri bruste
# procesele ruleaza app.worker.main(), fara importuri; os._exit opreste procesul fara nicio curatare
import os
import subprocess
import sys
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from email import message_from_bytes
from email.policy import default
from pathlib import Path

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import sessionmaker

from app.models import Notification, OutboxMessage
from app.services import persistence
from matching_helpers import eclipse, neo
from subscription_helpers import ANA, BEN, add, engine, sqlite_timeout  # noqa: F401  fixtures

PROJECT_ROOT = Path(__file__).resolve().parents[1]

WORKER = """
import os, sys, time
from datetime import datetime
from pathlib import Path
import app.worker as worker
import app.services.notifications as notifications
import app.mail.sender as sender_module
from app.mail.sender import EmailSendError, LocalFileSender

mode, folder, name = sys.argv[1], Path(sys.argv[2]), sys.argv[3]
worker.JOBS.clear()
worker.SCHEDULES.clear()

if os.environ.get("WORKER_NOW"):
    # ziua reamintirilor, fixa: testul nu depinde de miezul noptii
    worker.utc_now = lambda: datetime.fromisoformat(os.environ["WORKER_NOW"])

polled = []
real_poll = worker.Worker.poll
def poll(self):
    # verificarea completa: notificarile la aparitie si reamintirile
    try:
        return real_poll(self)
    finally:
        polled.append(True)
worker.Worker.poll = poll

class StopAfterTheFirstCheck:
    # worker-ul se opreste pe calea obisnuita, ca la Ctrl+C
    @staticmethod
    def sleep(seconds):
        time.sleep(0.05)
        if polled:
            raise KeyboardInterrupt
worker.time = StopAfterTheFirstCheck

real_send = LocalFileSender.send
def send(self, message):
    if mode == "exit-before-email":
        os._exit(9)
    if mode == "meet" and not (folder / name).exists():
        # primul email asteapta ca si celalalt proces sa ajunga la trimitere: suprapunere garantata
        (folder / name).touch()
        deadline = time.monotonic() + 30
        while len(list(folder.glob("worker-*"))) < 2:
            if time.monotonic() > deadline:
                os._exit(8)
            time.sleep(0.005)
    try:
        real_send(self, message)
    except EmailSendError:
        if mode == "exit-after-failure":
            os._exit(9)
        raise
    if mode == "exit-after-email":
        os._exit(9)
LocalFileSender.send = send

if mode in ("disk-full", "exit-after-failure"):
    # codul real al sender-ului, cu discul plin la publicarea fisierului
    def no_space(source, target):
        raise OSError(28, "No space left on device")
    sender_module.os.replace = no_space
if mode == "exit-before-closing":
    notifications._close = lambda db, message_id: os._exit(9)
raise SystemExit(worker.main())
"""


@pytest.fixture
def emails(tmp_path):
    return tmp_path / "emails"


@pytest.fixture
def start(engine, emails, tmp_path):  # noqa: F811
    processes = []

    def _start(mode="normal", name="worker-1", output=None, now=""):
        env = {**os.environ, "DATABASE_URL": f"sqlite:///{Path(engine.url.database).as_posix()}",
               "EMAIL_OUTPUT_DIR": str(output or emails), "WORKER_NOW": now}
        process = subprocess.Popen([sys.executable, "-c", WORKER, mode, str(tmp_path), name], cwd=PROJECT_ROOT,
                                   env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        processes.append(process)
        return process

    yield _start
    for process in processes:
        if process.poll() is None:
            process.kill()
            process.wait()


def finish(process, code=0) -> str:
    output, _ = process.communicate(timeout=60)
    assert process.returncode == code, output
    return output


@pytest.fixture
def factory(engine):  # noqa: F811
    return sessionmaker(bind=engine, autoflush=False)


@pytest.fixture
def appear(factory):
    def _appear(*numbers, days=5, **values):
        now = datetime.now(UTC).replace(tzinfo=None)
        day = (now + timedelta(days=days)).date()
        with factory() as db:
            ids = persistence.persist_neo_events(db, [neo(number, event_date=day, close_approach_date=day, **values)
                                                      for number in numbers]).new_event_ids
            db.execute(update(OutboxMessage).where(OutboxMessage.event_id.in_(ids))
                       .values(created_at=now - timedelta(minutes=1)))
            db.commit()
        return ids
    return _appear


@pytest.fixture
def subscribe(add):  # noqa: F811
    old = datetime.now(UTC).replace(tzinfo=None) - timedelta(days=1)
    return lambda user=ANA, **values: add(user, "NEO", created_at=old, **values)[0]


def states(factory):
    # (abonament, eveniment, stare, are sent_at) si cate mesaje sunt inca deschise
    with factory() as db:
        rows = [(row.subscription_id, row.event_id, row.status, row.sent_at is not None)
                for row in db.scalars(select(Notification).order_by(Notification.id))]
        still_open = [message.event_id for message in db.scalars(select(OutboxMessage)) if message.processed_at is None]
    return rows, still_open


def delivered(folder) -> Counter:
    messages = [message_from_bytes(path.read_bytes(), policy=default) for path in folder.glob("*.eml")]
    return Counter((message["To"], message["Subject"].split(":")[1].split(" on ")[0].strip()) for message in messages)


def test_two_processes_send_every_alert_exactly_once(start, factory, appear, subscribe, emails):
    # Ana: doua abonamente, unul doar pentru apropieri mici; Ben: unul; un al patrulea nu se potriveste niciodata
    wide, narrow, ben = subscribe(), subscribe(max_distance_km=500_000.0), subscribe(BEN)
    subscribe(BEN, max_distance_km=1.0)
    near = appear(*range(1, 9), miss_distance_km=400_000.0)
    far = appear(*range(11, 19), miss_distance_km=900_000.0)
    past = appear(*range(21, 25), days=-2)

    processes = [start("meet", f"worker-{number}") for number in (1, 2)]
    logs = [finish(process) for process in processes]

    # ambele procese chiar au trimis, si niciunul nu a avut erori
    assert all("Email written" in log and "Traceback" not in log for log in logs), logs
    rows, still_open = states(factory)
    expected = {(subscription, event_id) for event_id in near for subscription in (wide, narrow, ben)}
    expected |= {(subscription, event_id) for event_id in far for subscription in (wide, ben)}
    assert sorted(row[:2] for row in rows) == sorted(expected)
    assert {row[2:] for row in rows} == {("sent", True)}
    assert still_open == []

    # emailurile, numarate din fisiere: cate unul pentru fiecare abonament potrivit
    assert delivered(emails) == Counter(
        {("ana@example.com", f"Asteroid {number}"): 2 for number in range(1, 9)}
        | {("ana@example.com", f"Asteroid {number}"): 1 for number in range(11, 19)}
        | {("ben@example.com", f"Asteroid {number}"): 1 for number in (*range(1, 9), *range(11, 19))})
    # un mesaj vechi este inchis si numarat de un singur proces
    closed = [int(line.split("failed; ")[1].split()[0]) for log in logs for line in log.splitlines()
              if "old messages closed" in line]
    assert sum(closed) == len(past)


@pytest.mark.parametrize("mode, first_run, emails_to_ana", [
    # emailul nu a plecat, dar nici nu va fi retrimis: alerta Anei este pierduta
    ("exit-before-email", [("pending", False)], 0),
    ("exit-after-failure", [("pending", False)], 0),
    # emailul a plecat, dar starea nu a apucat sa fie salvata
    ("exit-after-email", [("pending", False)], 1),
    # tot ce s-a trimis este salvat; lipseste doar inchiderea mesajului
    ("exit-before-closing", [("sent", True), ("sent", True)], 1),
])
def test_a_killed_process_never_blocks_the_message(start, factory, appear, subscribe, emails, mode, first_run,
                                                   emails_to_ana):
    subscribe()
    subscribe(BEN)
    event_id, = appear(1)

    finish(start(mode), code=9)

    rows, still_open = states(factory)
    assert ([row[2:] for row in rows], still_open) == (first_run, [event_id])

    # la repornire: Ana nu primeste nimic in plus, Ben primeste exact un email, mesajul se inchide
    finish(start())

    rows, still_open = states(factory)
    assert ([row[2:] for row in rows], still_open) == ([first_run[0], ("sent", True)], [])
    assert delivered(emails) == +Counter({("ana@example.com", "Asteroid 1"): emails_to_ana,
                                          ("ben@example.com", "Asteroid 1"): 1})
    # nici alte reporniri nu mai schimba nimic
    finish(start())
    assert states(factory) == (rows, [])


def test_a_real_sender_failure_is_final(start, factory, appear, subscribe, emails):
    subscribe()
    subscribe(BEN)
    appear(1)

    log = finish(start("disk-full"))

    assert "0 sent, 2 failed" in log and "example.com" not in log
    rows, still_open = states(factory)
    assert ([row[2:] for row in rows], still_open) == ([("failed", False)] * 2, [])
    assert list(emails.iterdir()) == []
    # dupa eliberarea discului: fara reincercare automata, dar alertele noi pleaca
    second, = appear(2)
    finish(start())
    assert delivered(emails) == Counter({("ana@example.com", "Asteroid 2"): 1, ("ben@example.com", "Asteroid 2"): 1})


def test_an_unusable_email_folder_keeps_the_alerts(start, factory, appear, subscribe, emails, tmp_path):
    subscribe()
    event_id, = appear(1)
    # calea este a unui fisier, deci nicio scriere nu poate reusi
    blocked = tmp_path / "not-a-folder"
    blocked.touch()

    log = finish(start(output=blocked))

    assert "EMAIL_OUTPUT_DIR" in log
    assert states(factory) == ([], [event_id])
    # dupa corectarea configurarii, alerta pleaca
    finish(start())
    assert delivered(emails) == Counter({("ana@example.com", "Asteroid 1"): 1})
    assert states(factory)[1] == []


# ---------- reamintirile ----------

REMINDER_DAY = "2027-01-30T00:00:30"


@pytest.fixture
def upcoming(factory):
    # eclipse la 7 zile dupa REMINDER_DAY
    def _upcoming(*numbers):
        with factory() as db:
            return persistence.persist_eclipse_events(db, [
                eclipse(id=f"ECLIPSE-{number}", event_date=date(2027, 2, 6)) for number in numbers]).new_event_ids
    return _upcoming


def recipients(folder) -> Counter:
    return Counter(message_from_bytes(path.read_bytes(), policy=default)["To"] for path in folder.glob("*.eml"))


def test_two_processes_send_every_reminder_exactly_once(start, factory, upcoming, add, emails):  # noqa: F811
    ana, ben = add(ANA, "ECLIPSE")[0], add(BEN, "ECLIPSE")[0]
    events = upcoming(*range(8))

    processes = [start("meet", f"worker-{number}", now=REMINDER_DAY) for number in (1, 2)]
    logs = [finish(process) for process in processes]

    assert all("Email written" in log and "Traceback" not in log for log in logs), logs
    rows, _ = states(factory)
    assert sorted(row[:2] for row in rows) == sorted((owner, event_id) for owner in (ana, ben) for event_id in events)
    assert {row[2:] for row in rows} == {("sent", True)}
    assert recipients(emails) == Counter({"ana@example.com": 8, "ben@example.com": 8})


@pytest.mark.parametrize("mode, emails_to_ana", [("exit-before-email", 0), ("exit-after-email", 1)])
def test_a_killed_process_sends_the_other_reminders_after_a_restart(start, factory, upcoming, add, emails,  # noqa: F811
                                                                    mode, emails_to_ana):
    add(ANA, "ECLIPSE")
    add(BEN, "ECLIPSE")
    upcoming(1)

    finish(start(mode, now=REMINDER_DAY), code=9)
    assert [row[2:] for row in states(factory)[0]] == [("pending", False)]
    for _ in range(2):
        finish(start(now=REMINDER_DAY))

    assert [row[2:] for row in states(factory)[0]] == [("pending", False), ("sent", True)]
    assert recipients(emails) == +Counter({"ana@example.com": emails_to_ana, "ben@example.com": 1})
