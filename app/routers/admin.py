import logging
from typing import Annotated
from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from app.auth.dependencies import CurrentUser, require_role
from app.core.sources import IngestionSource
from app.database.connection import get_db
from app.models.ingestion import RunStatus
from app.schemas.ingestion import (IngestionRunDetails, IngestionRunListResponse,
                                   IngestionRunSummary)
from app.services.ingestion_runs import get_run, list_runs, request_run

logger = logging.getLogger(__name__)

# valoarea maxima a unei coloane INT in SQL Server; peste limita SQLite ar da eroare
MAX_INT = 2_147_483_647

require_admin = require_role("Admin")

# rolul e cerut pe tot routerul, ca o ruta noua sa nu poata ramane publica din greseala;
# FastAPI il verifica inaintea parametrilor, deci 401 si 403 au prioritate fata de 422
router = APIRouter(prefix="/api/admin/ingestion",
                   tags=["Admin"],
                   dependencies=[Depends(require_admin)],
                   responses={401: {"description": "Missing, invalid or expired token"},
                              403: {"description": "The Admin role is required"},
                              503: {"description": "Authentication is not configured or not available"}})


def _database_error(error: SQLAlchemyError, detail: str) -> HTTPException:
    # fara parametrii SQL in log
    error.hide_parameters = True
    logger.error("%s", detail, exc_info=error)
    return HTTPException(status_code=500, detail=detail)


@router.post("/{source}/run", response_model=IngestionRunSummary, status_code=202)
def request_ingestion_run(source: IngestionSource,
                          response: Response,
                          user: CurrentUser = Depends(require_admin),
                          db: Session = Depends(get_db)):
    """Request an import. The API only records the request; the worker (`python -m app.worker`) runs it.

    The run stays `requested` until a worker takes it. If a request for the same source is
    already waiting, that run is returned instead of a new one.
    """
    try:
        run, created = request_run(db, source)
        summary = IngestionRunSummary.model_validate(run)
    except SQLAlchemyError as error:
        raise _database_error(error, "Could not request the import") from error

    logger.info("Import requested by user %s: run %s, source %s (%s)",
                user.id, summary.id, source.value, "new" if created else "already waiting")
    response.headers["Location"] = f"{router.prefix}/runs/{summary.id}"
    return summary


@router.get("/runs", response_model=IngestionRunListResponse)
def get_ingestion_runs(source: IngestionSource | None = None,
                       status: RunStatus | None = None,
                       limit: Annotated[int, Query(ge=1, le=200)] = 50,
                       offset: Annotated[int, Query(ge=0, le=MAX_INT)] = 0,
                       db: Session = Depends(get_db)):
    """Import runs, newest first. The error message is only in the details of a run."""
    try:
        total_runs, runs = list_runs(db, source, status, limit, offset)
        return IngestionRunListResponse(total_runs=total_runs, limit=limit, offset=offset,
                                        runs=[IngestionRunSummary.model_validate(run) for run in runs])
    except SQLAlchemyError as error:
        raise _database_error(error, "Could not retrieve the ingestion runs") from error


@router.get("/runs/{run_id}", response_model=IngestionRunDetails,
            responses={404: {"description": "The run does not exist"}})
def get_ingestion_run(run_id: Annotated[int, Path(ge=1, le=MAX_INT)],
                      db: Session = Depends(get_db)):
    """Details of one import run, including the error message."""
    try:
        run = get_run(db, run_id)
    except SQLAlchemyError as error:
        raise _database_error(error, "Could not retrieve the ingestion runs") from error
    if run is None:
        raise HTTPException(status_code=404,
                            detail="Ingestion run not found")
    return IngestionRunDetails.model_validate(run)
