import logging
from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.auth.dependencies import CurrentUser, get_current_user
from app.core.dates import utc_today
from app.database.connection import get_db
from app.models.subscription import SubscriptionEventType
from app.schemas.matching import MatchingEventsResponse
from app.schemas.subscription import (MAX_INT, SubscriptionCreate, SubscriptionListResponse,
                                      SubscriptionResponse, SubscriptionUpdate)
from app.services import subscriptions as service
from app.services.matching_events import list_matching_events

logger = logging.getLogger(__name__)


def _readable(value):
    # un caracter Unicode incomplet ("\ud800") nu poate fi scris in raspuns
    return value.encode("utf-8", "backslashreplace").decode("utf-8") if isinstance(value, str) else value


def _error_details(errors) -> list[dict]:
    # fara valoarea primita: NaN sau textul invalid nu pot fi scrise in JSON, iar raspunsul ar fi 500
    details = []
    for error in errors:
        loc = tuple(error["loc"])
        if loc[0] == "body" and len(loc) > 2 and loc[1] in list(SubscriptionEventType):
            # Pydantic adauga tipul ales: ("body", "NEO", "max_distance_km")
            loc = ("body", *loc[2:])
        elif error["type"].startswith("union_tag"):
            loc = ("body", "event_type")
        details.append({"loc": [_readable(part) for part in loc], "msg": _readable(error["msg"]),
                        "type": error["type"]})
    return details


class SubscriptionRoute(APIRoute):
    # doar pentru rutele de aici; celelalte endpoint-uri pastreaza raspunsul 422 implicit
    def get_route_handler(self) -> Callable:
        handler = super().get_route_handler()

        async def readable_errors_handler(request: Request) -> Response:
            try:
                return await handler(request)
            except RequestValidationError as error:
                raise RequestValidationError(_error_details(error.errors())) from None
            except StarletteHTTPException as error:
                # rutele nu folosesc 400: vine de la FastAPI, pentru un corp care nu poate fi citit
                if error.status_code != 400:
                    raise
                raise RequestValidationError([{"loc": ("body",), "msg": "The body could not be parsed",
                                               "type": "json_invalid"}]) from None

        return readable_errors_handler


router = APIRouter(prefix="/api/subscriptions",
                   tags=["Subscriptions"],
                   route_class=SubscriptionRoute,
                   responses={401: {"description": "Missing, invalid or expired token"},
                              503: {"description": "Authentication is not configured or not available"}})

SubscriptionId = Annotated[int, Path(ge=1, le=MAX_INT)]
NOT_FOUND = {404: {"description": "The subscription does not exist or belongs to another user"}}
LIMIT_REACHED = {409: {"description": "Too many active subscriptions"}}


def database_error(error: SQLAlchemyError, detail: str) -> HTTPException:
    # fara parametrii SQL in log
    error.hide_parameters = True
    logger.error("%s", detail, exc_info=error)
    return HTTPException(status_code=500, detail=detail)


def _not_found() -> HTTPException:
    # acelasi raspuns si pentru abonamentul altcuiva, ca sa nu se afle ce id-uri exista
    return HTTPException(status_code=404, detail="Subscription not found")


def _limit_reached() -> HTTPException:
    return HTTPException(status_code=409,
                         detail=f"At most {service.MAX_ACTIVE_SUBSCRIPTIONS} active subscriptions are allowed")


@router.post("", response_model=SubscriptionResponse, status_code=201, responses=LIMIT_REACHED)
def create_subscription(data: SubscriptionCreate,
                        response: Response,
                        user: CurrentUser = Depends(get_current_user),
                        db: Session = Depends(get_db)):
    """Create an active subscription for the authenticated user.

    Only the criteria of the chosen event type are accepted; all of them are optional.
    """
    try:
        subscription = service.create_subscription(db, user.id, data)
    except service.SubscriptionLimitError:
        raise _limit_reached() from None
    except SQLAlchemyError as error:
        raise database_error(error, "Could not save the subscription") from error
    response.headers["Location"] = f"{router.prefix}/{subscription.id}"
    return subscription


@router.get("", response_model=SubscriptionListResponse)
def get_subscriptions(event_type: SubscriptionEventType | None = None,
                      is_active: bool | None = None,
                      limit: Annotated[int, Query(ge=1, le=200)] = 50,
                      offset: Annotated[int, Query(ge=0, le=MAX_INT)] = 0,
                      user: CurrentUser = Depends(get_current_user),
                      db: Session = Depends(get_db)):
    """The authenticated user's own subscriptions, newest first."""
    try:
        total, subscriptions = service.list_subscriptions(db, user.id, event_type, is_active, limit, offset)
    except SQLAlchemyError as error:
        raise database_error(error, "Could not retrieve the subscriptions") from error
    return {"total_subscriptions": total, "limit": limit, "offset": offset, "subscriptions": subscriptions}


@router.get("/{subscription_id}", response_model=SubscriptionResponse, responses=NOT_FOUND)
def get_subscription(subscription_id: SubscriptionId,
                     user: CurrentUser = Depends(get_current_user),
                     db: Session = Depends(get_db)):
    """One of the authenticated user's own subscriptions."""
    try:
        return service.get_subscription(db, user.id, subscription_id)
    except service.SubscriptionNotFoundError:
        raise _not_found() from None
    except SQLAlchemyError as error:
        raise database_error(error, "Could not retrieve the subscriptions") from error


@router.get("/{subscription_id}/matching-events", response_model=MatchingEventsResponse, responses=NOT_FOUND)
def get_matching_events(subscription_id: SubscriptionId,
                        limit: Annotated[int, Query(ge=1, le=200)] = 50,
                        offset: Annotated[int, Query(ge=0, le=MAX_INT)] = 0,
                        user: CurrentUser = Depends(get_current_user),
                        db: Session = Depends(get_db)):
    """Stored events dated today (UTC) or later that match the criteria of one of the user's own subscriptions.

    Works for inactive subscriptions too. It only reads: no email is sent and nothing is saved. Solar flares and
    CMEs are published after they start, so for them the list can only contain events of today.
    """
    try:
        event_type, total, events = list_matching_events(db, user.id, subscription_id, utc_today(), limit, offset)
    except service.SubscriptionNotFoundError:
        raise _not_found() from None
    except SQLAlchemyError as error:
        raise database_error(error, "Could not retrieve the matching events") from error
    return MatchingEventsResponse(event_type=event_type, total_events=total, limit=limit, offset=offset, events=events)


@router.patch("/{subscription_id}", response_model=SubscriptionResponse, responses=NOT_FOUND | LIMIT_REACHED)
def update_subscription(subscription_id: SubscriptionId,
                        data: SubscriptionUpdate,
                        user: CurrentUser = Depends(get_current_user),
                        db: Session = Depends(get_db)):
    """Change the sent fields only; the result must be valid for the event type.

    A criterion sent as null is cleared. `event_type` and `trigger` cannot be changed.
    """
    try:
        return service.update_subscription(db, user.id, subscription_id, data)
    except service.SubscriptionNotFoundError:
        raise _not_found() from None
    except service.SubscriptionLimitError:
        raise _limit_reached() from None
    except ValidationError as error:
        raise RequestValidationError([{**item, "loc": ("body", *item["loc"])}
                                      for item in error.errors()]) from None
    except SQLAlchemyError as error:
        raise database_error(error, "Could not save the subscription") from error


@router.delete("/{subscription_id}", status_code=204, responses=NOT_FOUND)
def delete_subscription(subscription_id: SubscriptionId,
                        user: CurrentUser = Depends(get_current_user),
                        db: Session = Depends(get_db)):
    """Delete the subscription and its notification history permanently. To pause it, set `is_active` to false instead."""
    try:
        service.delete_subscription(db, user.id, subscription_id)
    except service.SubscriptionNotFoundError:
        raise _not_found() from None
    except SQLAlchemyError as error:
        raise database_error(error, "Could not delete the subscription") from error
