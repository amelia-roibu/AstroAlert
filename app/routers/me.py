from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.auth.dependencies import CurrentUser, get_current_user
from app.database.connection import get_db
from app.routers.subscriptions import database_error
from app.schemas.me import MeResponse
from app.schemas.notification import NotificationListResponse
from app.schemas.subscription import MAX_INT
from app.services.notification_history import list_notifications

router = APIRouter(prefix="/api",
                   tags=["Current user"])

@router.get("/me", response_model=MeResponse,
            responses={401: {"description": "Missing, invalid or expired token"},
                       503: {"description": "Authentication is not configured or not available"}})
def get_me(user: CurrentUser = Depends(get_current_user)):
    """The authenticated user, as seen by the API.

    The user is created in the database on the first authenticated request.
    """
    return MeResponse(email=user.email, roles=sorted(user.roles))


@router.get("/me/notifications", response_model=NotificationListResponse,
            responses={401: {"description": "Missing, invalid or expired token"},
                       503: {"description": "Authentication is not configured or not available"}})
def get_my_notifications(limit: Annotated[int, Query(ge=1, le=200)] = 50,
                         offset: Annotated[int, Query(ge=0, le=MAX_INT)] = 0,
                         user: CurrentUser = Depends(get_current_user),
                         db: Session = Depends(get_db)):
    """The notifications of the authenticated user's own subscriptions, newest first.

    Deleting a subscription also deletes its notifications; deactivating it keeps them.
    """
    try:
        total, notifications = list_notifications(db, user.id, limit, offset)
    except SQLAlchemyError as error:
        raise database_error(error, "Could not retrieve the notifications") from error
    return NotificationListResponse(total_notifications=total, limit=limit, offset=offset, notifications=notifications)
