# linkul de dezabonare din emailuri: un token semnat, cu termen de expirare, pentru un singur abonament
# worker-ul creeaza linkul, iar API-ul il verifica, deci ambele au nevoie de acelasi UNSUBSCRIBE_SECRET

import re
from datetime import UTC, datetime, timedelta

import jwt

from app.core import config
from app.mail.sender import EmailConfigurationError, InvalidEmailError
from app.mail.templates import check_unsubscribe_url
from app.schemas.subscription import MAX_INT

# fix in cod: algoritmul nu se alege niciodata dupa header-ul token-ului
ALGORITHM = "HS256"
# un token semnat cu aceeasi cheie pentru alt scop nu este acceptat aici
AUDIENCE = "astroalert:unsubscribe"
LIFETIME = timedelta(days=90)
MIN_SECRET_BYTES = 32

_ID_RE = re.compile(r"[1-9][0-9]{0,9}")


class InvalidUnsubscribeTokenError(Exception):
    """The token is malformed, was not signed by this application or is for something else."""


class ExpiredUnsubscribeTokenError(Exception):
    """The token is genuine, but too old."""


def _secret() -> str:
    secret = config.UNSUBSCRIBE_SECRET
    if secret is None or len(secret.encode("utf-8", "surrogateescape")) < MIN_SECRET_BYTES:
        raise EmailConfigurationError(f"UNSUBSCRIBE_SECRET must have at least {MIN_SECRET_BYTES} bytes")
    return secret


def _unusable_secret() -> EmailConfigurationError:
    return EmailConfigurationError("UNSUBSCRIBE_SECRET cannot be used as a signing key")


def _create_token(subscription_id: int, created_at: datetime, now: datetime) -> str:
    # created_at identifica abonamentul impreuna cu id-ul: SQLite poate da id-ul unui abonament sters
    # altuia nou, iar un link vechi nu trebuie sa il dezactiveze
    # continutul este doar semnat, nu criptat, deci fara email sau alte date personale
    claims = {"aud": AUDIENCE, "sub": str(subscription_id), "created_at": created_at.isoformat(),
              "exp": now + LIFETIME}
    try:
        return jwt.encode(claims, _secret(), algorithm=ALGORITHM)
    except (jwt.PyJWTError, ValueError):
        # de ex. o cheie publica PEM pusa din greseala; mesajul original poate contine valoarea
        raise _unusable_secret() from None


def unsubscribe_link(subscription_id: int, created_at: datetime, now: datetime | None = None) -> str:
    # dupa "#": browserul nu trimite serverului aceasta parte, deci token-ul nu ajunge in logurile de acces
    return f"{config.UNSUBSCRIBE_URL}#token={_create_token(subscription_id, created_at, now or datetime.now(UTC))}"


def check_unsubscribe_configuration() -> None:
    # inainte de orice trimitere: altfel toate emailurile ar ramane esuate, fara reincercare
    try:
        check_unsubscribe_url(config.UNSUBSCRIBE_URL)
    except InvalidEmailError as error:
        raise EmailConfigurationError(str(error)) from None
    if "#" in config.UNSUBSCRIBE_URL:
        raise EmailConfigurationError("UNSUBSCRIBE_URL must not contain '#'")
    _create_token(1, datetime(2026, 1, 1), datetime.now(UTC))


def read_token(token: str) -> tuple[int, datetime]:
    """(subscription id, its created_at). Errors never contain the token."""
    secret = _secret()
    try:
        # semnatura este verificata inaintea expirarii
        claims = jwt.decode(token, secret, algorithms=[ALGORITHM], audience=AUDIENCE,
                            options={"require": ["exp", "aud", "sub", "created_at"]})
        subscription_id, created_at = claims["sub"], datetime.fromisoformat(claims["created_at"])
    except jwt.ExpiredSignatureError:
        raise ExpiredUnsubscribeTokenError from None
    except jwt.InvalidKeyError:
        raise _unusable_secret() from None
    except (jwt.PyJWTError, ValueError, TypeError):
        raise InvalidUnsubscribeTokenError from None
    if not _ID_RE.fullmatch(subscription_id) or int(subscription_id) > MAX_INT:
        raise InvalidUnsubscribeTokenError
    return int(subscription_id), created_at
