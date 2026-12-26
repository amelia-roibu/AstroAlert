from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.auth.dependencies import require_role
from app.database.connection import get_db
from app.models.subscription import SubscriptionEventType
from app.routers.subscriptions import database_error
from app.schemas.subscription import MAX_INT, AdminSubscriptionListResponse
from app.services.subscriptions import list_subscriptions

# doar citire; rolul e cerut pe tot routerul, deci 401 si 403 au prioritate fata de 422
router = APIRouter(prefix="/api/admin/subscriptions",
                   tags=["Admin"],
                   dependencies=[Depends(require_role("Admin"))],
                   responses={401: {"description": "Missing, invalid or expired token"},
                              403: {"description": "The Admin role is required"},
                              503: {"description": "Authentication is not configured or not available"}})


@router.get("", response_model=AdminSubscriptionListResponse)
def get_all_subscriptions(user_id: Annotated[int | None, Query(ge=1, le=MAX_INT)] = None,
                          event_type: SubscriptionEventType | None = None,
                          is_active: bool | None = None,
                          limit: Annotated[int, Query(ge=1, le=200)] = 50,
                          offset: Annotated[int, Query(ge=0, le=MAX_INT)] = 0,
                          db: Session = Depends(get_db)):
    """Subscriptions of all users, newest first, without their emails."""
    try:
        total, subscriptions = list_subscriptions(db, user_id, event_type, is_active, limit, offset)
    except SQLAlchemyError as error:
        raise database_error(error, "Could not retrieve the subscriptions") from error
    return {"total_subscriptions": total, "limit": limit, "offset": offset, "subscriptions": subscriptions}
