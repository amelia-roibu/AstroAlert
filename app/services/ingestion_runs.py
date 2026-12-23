# evidenta rularilor de import (tabela ingestion_runs)
# fiecare functie foloseste propria sesiune, niciodata sesiunea importului:
# persist_* face rollback pe sesiunea lui la erori, iar o rulare esuata
# trebuie sa ramana inregistrata chiar daca importul a fost anulat
# (request_run, list_runs si get_run sunt pentru API si folosesc sesiunea cererii HTTP)

from datetime import UTC, datetime
from typing import Callable, Literal

from sqlalchemy import func, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.database.connection import SessionLocal
from app.models import IngestionRun
from app.models.ingestion import ERROR_MESSAGE_LENGTH, RunStatus
from app.services.meteor_dataset import DatasetError
from app.services.nasa_errors import (NasaConfigurationError, NasaDataError, NasaResponseError,
                                      NasaUnavailableError,)
from app.services.persistence import SaveResult

ErrorType = Literal["nasa_unavailable", "nasa_rate_limited", "configuration_error",
                    "parse_error", "db_error", "unexpected_error"]

SessionFactory = Callable[[], Session]


def utc_now() -> datetime:
    # UTC fara tzinfo, ca la restul coloanelor DateTime din proiect
    return datetime.now(UTC).replace(tzinfo=None)


def classify_error(error: BaseException) -> ErrorType:
    if isinstance(error, NasaResponseError):
        if error.status_code == 429:
            return "nasa_rate_limited"
        if error.status_code in (401, 403):
            return "configuration_error"
        if error.status_code >= 500:
            return "nasa_unavailable"
        return "unexpected_error"
    if isinstance(error, NasaUnavailableError):
        return "nasa_unavailable"
    if isinstance(error, NasaConfigurationError):
        return "configuration_error"
    if isinstance(error, (NasaDataError, DatasetError)):
        return "parse_error"
    if isinstance(error, SQLAlchemyError):
        return "db_error"
    return "unexpected_error"


def format_error_message(error: BaseException) -> str:
    return f"{type(error).__name__}: {error}"[:ERROR_MESSAGE_LENGTH]


def start_run(source: str, session_factory: SessionFactory = SessionLocal) -> int:
    # rularea porneste imediat: requested_at = started_at
    now = utc_now()
    with session_factory() as session:
        run = IngestionRun(source=source, status="running", requested_at=now, started_at=now)
        session.add(run)
        session.commit()
        return run.id


def request_run(db: Session, source: str) -> tuple[IngestionRun, bool]:
    # returneaza (rularea, True daca e noua); o cerere care asteapta deja e refolosita, ca
    # apasarile repetate sa nu adune importuri identice cat timp worker-ul e oprit
    # verificarea si inserarea nu sunt atomice: doua cereri simultane pot crea doua rulari,
    # ceea ce e inofensiv, pentru ca importul e idempotent
    waiting = db.scalars(select(IngestionRun)
                         .where(IngestionRun.source == source,
                                IngestionRun.status == "requested")
                         .order_by(IngestionRun.requested_at, IngestionRun.id)
                         .limit(1)).first()
    if waiting is not None:
        return waiting, False
    run = IngestionRun(source=source, status="requested", requested_at=utc_now())
    db.add(run)
    db.commit()
    # recitirea explicita: facuta abia la construirea raspunsului, o eroare a ei ar ajunge
    # la router impachetata de Pydantic, nu ca SQLAlchemyError
    db.refresh(run)
    return run, True


def list_runs(db: Session, source: str | None, status: RunStatus | None,
              limit: int, offset: int) -> tuple[int, list[IngestionRun]]:
    # returneaza (cate rulari respecta filtrele, pagina ceruta)
    filters = []
    if source is not None:
        filters.append(IngestionRun.source == source)
    if status is not None:
        filters.append(IngestionRun.status == status)
    total = db.scalar(select(func.count()).select_from(IngestionRun).where(*filters))
    runs = db.scalars(select(IngestionRun).where(*filters)
                      .order_by(IngestionRun.requested_at.desc(), IngestionRun.id.desc())
                      .limit(limit).offset(offset))
    return total, list(runs)


def get_run(db: Session, run_id: int) -> IngestionRun | None:
    return db.get(IngestionRun, run_id)


def claim_requested_run(session_factory: SessionFactory = SessionLocal) -> tuple[int, str] | None:
    # preia cea mai veche cerere si returneaza (id, source); None = nu exista cereri
    # UPDATE-ul conditionat de status e atomic: daca alt worker a preluat intre timp
    # cererea, modificam 0 randuri si trecem la urmatoarea
    while True:
        with session_factory() as session:
            requested = session.execute(select(IngestionRun.id, IngestionRun.source)
                                        .where(IngestionRun.status == "requested")
                                        .order_by(IngestionRun.requested_at, IngestionRun.id)
                                        .limit(1)).first()
            if requested is None:
                return None
            claimed = session.execute(update(IngestionRun)
                                      .where(IngestionRun.id == requested.id,
                                             IngestionRun.status == "requested")
                                      .values(status="running", started_at=utc_now()))
            session.commit()
            if claimed.rowcount == 1:
                return requested.id, requested.source


def has_successful_run_since(source: str, since: datetime,
                             session_factory: SessionFactory = SessionLocal) -> bool:
    # conteaza momentul inceperii: el decide ce zile a descarcat importul
    with session_factory() as session:
        return session.execute(select(IngestionRun.id)
                               .where(IngestionRun.source == source,
                                      IngestionRun.status == "succeeded",
                                      IngestionRun.started_at >= since)
                               .limit(1)).first() is not None


def _get_run(session: Session, run_id: int) -> IngestionRun:
    run = session.get(IngestionRun, run_id)
    if run is None:
        raise LookupError(f"Ingestion run {run_id} does not exist")
    return run


def finish_run(run_id: int, fetched: int, result: SaveResult,
               session_factory: SessionFactory = SessionLocal) -> None:
    with session_factory() as session:
        run = _get_run(session, run_id)
        run.status = "succeeded"
        run.finished_at = utc_now()
        run.records_fetched = fetched
        run.records_inserted = result.inserted
        run.records_updated = result.updated
        session.commit()


def fail_run(run_id: int, error: BaseException,
             session_factory: SessionFactory = SessionLocal) -> None:
    with session_factory() as session:
        run = _get_run(session, run_id)
        run.status = "failed"
        run.finished_at = utc_now()
        run.error_type = classify_error(error)
        run.error_message = format_error_message(error)
        session.commit()
