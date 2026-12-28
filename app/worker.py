# worker-ul local: python -m app.worker
# porneste importurile dupa program, preia cererile "requested" din ingestion_runs
# si trimite notificarile pentru evenimentele noi din outbox si reamintirile zilnice
# (in Azure, rolul lui va fi preluat de Azure Functions)

import logging
import threading
import time
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Callable

from apscheduler.executors.pool import ThreadPoolExecutor
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy.exc import SQLAlchemyError

from app.database.connection import SessionLocal
from app.jobs.registry import JOBS
from app.mail.sender import EmailConfigurationError, create_email_sender
from app.services.ingestion_runs import (SessionFactory, claim_requested_run, fail_run,
                                         has_successful_run_since, utc_now,)
from app.services.notifications import process_outbox
from app.services.reminders import send_reminders

logger = logging.getLogger(__name__)

POLL_SECONDS = 30


def start_of_day(now: datetime) -> datetime:
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


def start_of_six_hours(now: datetime) -> datetime:
    return start_of_day(now).replace(hour=now.hour - now.hour % 6)


def start_of_month(now: datetime) -> datetime:
    return start_of_day(now).replace(day=1)


def start_of_year(now: datetime) -> datetime:
    return start_of_month(now).replace(month=1)


@dataclass(frozen=True)
class Schedule:
    # trigger = cand porneste importul; period_start = inceputul perioadei UTC curente,
    # in care sursa trebuie sa aiba un import reusit
    trigger: CronTrigger
    period_start: Callable[[datetime], datetime]


# fiecare sursa din registry are un program; toate orele sunt UTC
SCHEDULES: dict[str, Schedule] = {
    "neo": Schedule(CronTrigger(hour="0,6,12,18", minute=0, timezone=UTC), start_of_six_hours),
    "solar-flares": Schedule(CronTrigger(hour="0,6,12,18", minute=15, timezone=UTC), start_of_six_hours),
    "cmes": Schedule(CronTrigger(hour="0,6,12,18", minute=30, timezone=UTC), start_of_six_hours),
    "eclipses": Schedule(CronTrigger(day=1, hour=5, minute=0, timezone=UTC), start_of_month),
    # setul de date este local si fix
    "meteor-showers": Schedule(CronTrigger(month=1, day=1, hour=4, minute=0, timezone=UTC), start_of_year),
}


class Worker:
    def __init__(self, session_factory: SessionFactory = SessionLocal):
        self.session_factory = session_factory
        # dupa oprire nu mai incepe niciun import; cel activ se termina
        self.stopping = threading.Event()
        self.recovered = False
        # ultima zi UTC cu reamintirile verificate; dupa o repornire se verifica din nou, fara emailuri duble
        self.reminded_on: date | None = None

    def run_import(self, source: str, run_id: int | None = None) -> None:
        # un import esuat nu opreste worker-ul si nu este reincercat aici
        # o cerere deja preluata ruleaza oricum, ca sa nu ramana blocata in "running"
        if run_id is None and self.stopping.is_set():
            return
        try:
            finished_id = JOBS[source](session_factory=self.session_factory, run_id=run_id)
        except Exception as error:
            # traceback-ul e deja logat de job
            logger.error("Import '%s' failed: %s: %s", source, type(error).__name__, error)
        else:
            logger.info("Import '%s' finished (run %s)", source, finished_id)

    def recover_missed_imports(self) -> None:
        # la pornire: o singura incercare pentru sursele fara import reusit in perioada curenta
        for source, schedule in SCHEDULES.items():
            try:
                up_to_date = has_successful_run_since(source, schedule.period_start(utc_now()),
                                                      self.session_factory)
            except SQLAlchemyError:
                logger.exception("Could not check the last import of '%s'", source)
                continue
            if not up_to_date:
                self.run_import(source)

    def process_requested_runs(self) -> None:
        while not self.stopping.is_set():
            claimed = claim_requested_run(self.session_factory)
            if claimed is None:
                return
            run_id, source = claimed
            if source in JOBS:
                self.run_import(source, run_id)
            else:
                logger.error("Run %s requested an unknown source: %r", run_id, source)
                fail_run(run_id, ValueError(f"Unknown source: {source}"), self.session_factory)

    def poll(self) -> None:
        # cererile sunt primele: una reusita poate face inutila recuperarea sursei ei
        self.process_requested_runs()
        if not self.recovered:
            self.recovered = True
            self.recover_missed_imports()
        self.send_notifications()
        self.send_daily_reminders()

    def send_notifications(self) -> None:
        # o eroare (de ex. EMAIL_FROM gresit) lasa mesajele neprocesate, pentru urmatoarea verificare
        try:
            process_outbox(self.session_factory, create_email_sender(), self.stopping.is_set)
        except EmailConfigurationError as error:
            # fara traceback: se repeta la fiecare verificare, pana la corectarea valorii
            logger.error("The notifications could not be processed: %s", error)
        except Exception:
            logger.exception("The notifications could not be processed")

    def send_daily_reminders(self) -> None:
        # la prima verificare din fiecare zi UTC, nu la o ora fixa: worker-ul local nu ruleaza permanent
        # dupa o eroare ziua ramane neterminata, deci se reia la urmatoarea verificare
        today = utc_now().date()
        if self.reminded_on == today:
            return
        try:
            send_reminders(self.session_factory, create_email_sender(), today, self.stopping.is_set)
        except EmailConfigurationError as error:
            logger.error("The reminders could not be sent: %s", error)
        except Exception:
            logger.exception("The reminders could not be sent")
        else:
            self.reminded_on = today

    def create_scheduler(self) -> BackgroundScheduler:
        # un singur fir de executie pentru toate sarcinile = cel mult un import activ
        # fara misfire_grace_time, o sarcina care si-a asteptat randul ar fi sarita
        scheduler = BackgroundScheduler(executors={"default": ThreadPoolExecutor(max_workers=1)},
                                        job_defaults={"misfire_grace_time": None, "coalesce": True,
                                                      "max_instances": 1},
                                        timezone=UTC)
        # prima verificare are loc imediat si include recuperarea importurilor ratate
        scheduler.add_job(self.poll, "interval", seconds=POLL_SECONDS,
                          next_run_time=datetime.now(UTC), id="poll")
        for source, schedule in SCHEDULES.items():
            scheduler.add_job(self.run_import, schedule.trigger, args=[source], id=source)
        return scheduler


def main() -> int:
    logging.basicConfig(level=logging.INFO)
    # httpx scrie la INFO fiecare cerere, cu url-ul complet
    logging.getLogger("httpx").setLevel(logging.WARNING)
    # APScheduler scrie la INFO fiecare verificare de la 30 de secunde
    logging.getLogger("apscheduler").setLevel(logging.WARNING)

    worker = Worker()
    scheduler = worker.create_scheduler()
    scheduler.start()
    logger.info("Worker started; press Ctrl+C to stop")
    try:
        # pe Windows, Ctrl+C intrerupe sleep, dar nu si asteptarea din BlockingScheduler
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        logger.info("Stopping; an import in progress is allowed to finish")
        worker.stopping.set()
        scheduler.shutdown(wait=True)
    logger.info("Worker stopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
