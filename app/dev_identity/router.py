# furnizorul de identitate pentru dezvoltare: login local si cheile publice (JWKS)
# app/main.py il incarca doar cand APP_ENV=development; nu este un sistem de conturi

import hashlib
import hmac
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from urllib.parse import urlsplit

import jwt
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field

from app.core import config
from app.dev_identity.keys import SigningKey, SigningKeyError, load_or_create_signing_key

logger = logging.getLogger(__name__)

PREFIX = "/dev/identity"
TOKEN_LIFETIME_SECONDS = 3600
LOOPBACK_ADDRESSES = ("127.0.0.1", "::1")
LOCAL_HOSTS = (*LOOPBACK_ADDRESSES, "localhost")
FORWARDING_HEADERS = ("forwarded", "x-forwarded-for", "x-real-ip")


@dataclass(frozen=True)
class DevUser:
    oid: str
    role: str


# parola este comuna, deci cine o stie poate alege orice utilizator, inclusiv admin
USERS = {"user": DevUser("0d5b6a3e-1c1f-4c57-9a50-6f1f2f0f0001", "User"),
         "user2": DevUser("0d5b6a3e-1c1f-4c57-9a50-6f1f2f0f0002", "User"),
         "admin": DevUser("0d5b6a3e-1c1f-4c57-9a50-6f1f2f0f0003", "Admin")}


def _has_local_host(url: str) -> bool:
    try:
        return urlsplit(url).hostname in LOCAL_HOSTS
    except ValueError:
        return False


def _require_loopback(request: Request) -> None:
    # antetele de proxy sunt refuzate: cu FORWARDED_ALLOW_IPS=* uvicorn ar lua adresa
    # clientului din ele, iar oricine s-ar putea declara 127.0.0.1
    # Host: un site al carui nume DNS ajunge sa indice 127.0.0.1 ar putea trimite cereri
    # din browserul dezvoltatorului
    is_local = (request.client is not None and request.client.host in LOOPBACK_ADDRESSES
                and _has_local_host(f"//{request.headers.get('host', '')}"))
    if not is_local or any(name in request.headers for name in FORWARDING_HEADERS):
        logger.warning("Development identity provider: non-local request refused")
        raise HTTPException(status_code=403, detail="Only local requests are allowed")


class LocalOnlyRoute(APIRoute):
    # o dependenta obisnuita ar rula abia dupa citirea corpului cererii
    def get_route_handler(self) -> Callable:
        handler = super().get_route_handler()

        async def local_only_handler(request: Request) -> Response:
            _require_loopback(request)
            try:
                return await handler(request)
            except RequestValidationError:
                # raspunsul implicit ar repeta corpul cererii, deci si parola
                raise HTTPException(status_code=422, detail="Invalid request body") from None

        return local_only_handler


router = APIRouter(prefix=PREFIX,
                   tags=["Development identity provider"],
                   route_class=LocalOnlyRoute,
                   responses={403: {"description": "The request does not come from this computer"},
                              503: {"description": "The provider is not configured correctly"}})


class LoginRequest(BaseModel):
    username: str
    password: str


class TokenResponse(BaseModel):
    access_token: str = Field(description="JWT access token, sent as a Bearer token")
    token_type: str = "Bearer"
    expires_in: int = Field(default=TOKEN_LIFETIME_SECONDS, description="Lifetime in seconds")


class JwksResponse(BaseModel):
    keys: list[dict[str, str]]


def _configuration_problem() -> str | None:
    settings = {"DEV_IDENTITY_PASSWORD": config.DEV_IDENTITY_PASSWORD,
                "AUTH_ISSUER": config.AUTH_ISSUER,
                "AUTH_AUDIENCE": config.AUTH_AUDIENCE,
                "AUTH_JWKS_URL": config.AUTH_JWKS_URL}
    missing = [name for name, value in settings.items() if not value]
    if missing:
        return f"missing {', '.join(missing)}"

    # a doua protectie: langa setarile altui furnizor (Entra) nu se emite niciun token
    if (not _has_local_host(config.AUTH_ISSUER)
            or config.AUTH_ISSUER != f"http://{urlsplit(config.AUTH_ISSUER).netloc}{PREFIX}"):
        return f"AUTH_ISSUER must be http://127.0.0.1:<port>{PREFIX}"
    if config.AUTH_JWKS_URL != f"{config.AUTH_ISSUER}/jwks":
        return "AUTH_JWKS_URL must be AUTH_ISSUER followed by /jwks"
    return None


@lru_cache(maxsize=1)
def _load_key() -> SigningKey:
    # o eroare nu ramane in cache, deci dupa reparare nu e nevoie de repornire;
    # doua prime cereri simultane citesc acelasi fisier, deci obtin aceeasi cheie
    return load_or_create_signing_key(config.DEV_IDENTITY_KEY_FILE)


def _get_signing_key() -> SigningKey:
    problem = _configuration_problem()
    if problem is None:
        try:
            return _load_key()
        except SigningKeyError as error:
            problem = str(error)
    logger.error("Development identity provider is not configured: %s", problem)
    raise HTTPException(status_code=503,
                        detail="Development identity provider is not configured")


def _password_matches(password: str) -> bool:
    # se compara amprente de lungime fixa, ca durata sa nu depinda nici de lungimea parolei
    # surrogatepass: JSON poate contine caractere care altfel nu pot fi codificate
    given, expected = (hashlib.sha256(value.encode("utf-8", "surrogatepass")).digest()
                       for value in (password, config.DEV_IDENTITY_PASSWORD))
    return hmac.compare_digest(given, expected)


@router.post("/login", response_model=TokenResponse,
             responses={401: {"description": "Invalid username or password"},
                        422: {"description": "Invalid request body"}})
def login(credentials: LoginRequest, response: Response):
    """Issue an access token for a predefined user: `user`, `user2` or `admin`.

    For local development only. All users share the password from DEV_IDENTITY_PASSWORD.
    """
    key = _get_signing_key()
    # parola se verifica si pentru un utilizator necunoscut, iar raspunsul este acelasi
    password_matches = _password_matches(credentials.password)
    user = USERS.get(credentials.username)
    if user is None or not password_matches:
        raise HTTPException(status_code=401, detail="Invalid username or password")

    now = int(time.time())
    # scp: prezent la Entra doar in token-urile de utilizator; API-ul nu il cere inca (#49)
    claims = {"iss": config.AUTH_ISSUER,
              "aud": config.AUTH_AUDIENCE,
              "iat": now,
              "nbf": now,
              "exp": now + TOKEN_LIFETIME_SECONDS,
              "oid": user.oid,
              "email": f"{credentials.username}@example.test",
              "roles": [user.role],
              "scp": "access_as_user"}
    response.headers["Cache-Control"] = "no-store"
    return TokenResponse(access_token=jwt.encode(claims, key.private_key, algorithm="RS256",
                                                 headers={"kid": key.kid}))


# async: API-ul isi descarca singur cheile, iar cererile care le asteapta ocupa fire de
# executie; ruta aceasta trebuie sa raspunda si cand toate firele sunt ocupate
@router.get("/jwks", response_model=JwksResponse)
async def get_jwks():
    """Public keys used by the API to validate the tokens."""
    return JwksResponse(keys=[_get_signing_key().public_jwk])
