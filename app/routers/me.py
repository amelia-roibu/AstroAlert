from fastapi import APIRouter, Depends
from app.auth.dependencies import CurrentUser, get_current_user
from app.schemas.me import MeResponse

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
