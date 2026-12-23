import logging
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from threading import Lock
from typing import Literal

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.auth.errors import KeysUnavailableError, TokenRejectedError
from app.auth.jwks import JwksClient
from app.auth.tokens import TokenValidator
from app.core import config
from app.database.connection import get_db
from app.services.users import get_or_create_user

logger = logging.getLogger(__name__)

# auto_error=False: raspunsul 401 este construit mai jos, cu mesajul nostru
bearer_scheme = HTTPBearer(auto_error=False)

_validator_lock = Lock()


@dataclass(frozen=True)
class CurrentUser:
    # valori simple, nu obiectul ORM: raman valabile si dupa commit sau
    # dupa inchiderea sesiunii
    id: int
    entra_object_id: str
    email: str | None
    roles: frozenset[str]


@lru_cache(maxsize=1)
def _build_token_validator() -> TokenValidator:
    settings = {"AUTH_ISSUER": config.AUTH_ISSUER,
                "AUTH_AUDIENCE": config.AUTH_AUDIENCE,
                "AUTH_JWKS_URL": config.AUTH_JWKS_URL}
    missing = [name for name, value in settings.items() if not value]
    if missing:
        raise ValueError(f"missing {', '.join(missing)}")

    return TokenValidator(issuer=config.AUTH_ISSUER,
                          audience=config.AUTH_AUDIENCE,
                          jwks=JwksClient(config.AUTH_JWKS_URL))


def get_token_validator() -> TokenValidator:
    # o singura instanta, ca toate cererile sa foloseasca acelasi cache de chei
    # lru_cache singur nu garanteaza asta la doua prime cereri simultane
    try:
        with _validator_lock:
            return _build_token_validator()
    except ValueError as error:
        logger.error("Authentication is not configured: %s", error)
        raise HTTPException(status_code=503,
                            detail="Authentication is not configured") from error


# def simplu, nu async: descarcarea cheilor si baza de date sunt blocante
def get_current_user(credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
                     validator: TokenValidator = Depends(get_token_validator),
                     db: Session = Depends(get_db)) -> CurrentUser:
    if credentials is None:
        raise HTTPException(status_code=401,
                            detail="Not authenticated",
                            headers={"WWW-Authenticate": "Bearer"})

    try:
        claims = validator.validate(credentials.credentials)
    except TokenRejectedError as error:
        logger.info("Access token rejected: %s", error)
        raise HTTPException(status_code=401,
                            detail="Invalid or expired token",
                            headers={"WWW-Authenticate": 'Bearer error="invalid_token"'}) from error
    except KeysUnavailableError as error:
        raise HTTPException(status_code=503,
                            detail="Authentication is temporarily unavailable",
                            headers={"Retry-After": "30"}) from error

    try:
        user = get_or_create_user(db, claims.entra_object_id, claims.email)
        # dupa commit, citirea atributelor face un SELECT, deci poate esua si ea
        return CurrentUser(id=user.id,
                           entra_object_id=user.entra_object_id,
                           email=user.email,
                           roles=claims.roles)
    except SQLAlchemyError as error:
        # mesajul erorii ar include parametrii SQL, adica oid-ul si emailul
        error.hide_parameters = True
        logger.exception("Database error while loading the user")
        db.rollback()
        raise HTTPException(status_code=500,
                            detail="Could not load the user") from error


def require_role(role: Literal["Admin"]) -> Callable[..., CurrentUser]:
    # orice utilizator autentificat este implicit "User"; se verifica doar rolurile in plus
    def check_role(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        if role not in user.roles:
            raise HTTPException(status_code=403,
                                detail="Insufficient permissions")
        return user

    return check_role
