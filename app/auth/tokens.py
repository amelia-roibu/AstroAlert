# validarea unui access token JWT; fara FastAPI si fara baza de date
import re
from dataclasses import dataclass

import jwt

from app.auth.errors import TokenRejectedError
from app.auth.jwks import JwksClient

# fix in cod: algoritmul nu se alege niciodata dupa header-ul token-ului
ALGORITHM = "RS256"
# toleranta pentru ceasuri nesincronizate
LEEWAY_SECONDS = 60
MAX_EMAIL_LENGTH = 320

_GUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


@dataclass(frozen=True)
class TokenClaims:
    entra_object_id: str
    email: str | None
    roles: frozenset[str]


def _read_kid(token: str) -> str:
    try:
        header = jwt.get_unverified_header(token)
    # ValueError: text care nu poate fi codificat UTF-8
    # "from None": mesajele PyJWT pot contine valori din token
    except (jwt.PyJWTError, ValueError):
        raise TokenRejectedError("The token is malformed.") from None

    if header.get("alg") != ALGORITHM:
        raise TokenRejectedError("The token algorithm is not allowed.")
    kid = header.get("kid")
    if not isinstance(kid, str) or not kid:
        raise TokenRejectedError("The token has no key ID.")
    return kid


def _read_object_id(claims: dict) -> str:
    object_id = claims["oid"]
    if not isinstance(object_id, str) or not _GUID_RE.fullmatch(object_id.lower()):
        raise TokenRejectedError("The oid claim is not a valid GUID.")
    return object_id.lower()


def _read_roles(claims: dict) -> frozenset[str]:
    # lipsa claim-ului inseamna utilizator fara roluri; un claim prezent, dar gresit, se respinge
    roles = claims.get("roles", [])
    if not isinstance(roles, list) or not all(isinstance(role, str) for role in roles):
        raise TokenRejectedError("The roles claim is not a list of strings.")
    return frozenset(roles)


def _read_email(claims: dict) -> str | None:
    # doar date de contact, nu identitate: o valoare gresita se ignora
    email = claims.get("email")
    if not isinstance(email, str):
        return None
    email = email.strip()
    # isprintable exclude liniile noi (ar putea ajunge in antetele emailurilor) si
    # caracterele care nu pot fi salvate in baza de date
    if not 0 < len(email) <= MAX_EMAIL_LENGTH or not email.isprintable():
        return None
    return email


@dataclass(frozen=True)
class TokenValidator:
    issuer: str
    audience: str
    jwks: JwksClient

    def validate(self, token: str) -> TokenClaims:
        key = self.jwks.get_key(_read_kid(token))
        try:
            claims = jwt.decode(token, key, algorithms=[ALGORITHM],
                                audience=self.audience, issuer=self.issuer,
                                leeway=LEEWAY_SECONDS,
                                options={"require": ["exp", "iss", "aud", "oid"]})
        except jwt.ExpiredSignatureError:
            raise TokenRejectedError("The token has expired.") from None
        except jwt.InvalidAudienceError:
            raise TokenRejectedError("The token audience is not accepted.") from None
        except jwt.InvalidIssuerError:
            raise TokenRejectedError("The token issuer is not accepted.") from None
        except jwt.PyJWTError:
            raise TokenRejectedError("The token signature or claims are not valid.") from None

        # token al unei aplicatii, fara utilizator
        if claims.get("idtyp") == "app":
            raise TokenRejectedError("Application tokens are not accepted.")
        return TokenClaims(entra_object_id=_read_object_id(claims),
                           email=_read_email(claims),
                           roles=_read_roles(claims))
