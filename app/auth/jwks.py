# descarcarea si pastrarea in memorie a cheilor publice (JWKS) cu care se verifica token-urile
# nu folosim PyJWKClient: cand ii expira cache-ul si serverul nu raspunde, refuza si token-urile valide
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace

import httpx
import jwt

from app.auth.errors import KeysUnavailableError, TokenRejectedError

logger = logging.getLogger(__name__)

# dupa o ora cheile se reimprospateaza; daca nu se poate, cele vechi mai sunt acceptate pana la 24 de ore
FRESH_SECONDS = 3600
MAX_STALE_SECONDS = 86400
# un kid necunoscut poate insemna rotatia cheilor, dar poate fi si inventat: limitam descarcarile
MIN_REFRESH_SECONDS = 300
# pauza dupa o descarcare esuata
RETRY_SECONDS = 30
TIMEOUT_SECONDS = 5
# cate cereri pot astepta simultan o descarcare; fara limita, cereri anonime cu kid
# inventat ar ocupa toate firele serverului si ar bloca si endpoint-urile publice
MAX_WAITING_REQUESTS = 5

MIN_KEY_BITS = 2048
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")


@dataclass(frozen=True)
class _State:
    # se inlocuieste intreaga, ca un fir care citeste fara lock sa nu vada valori amestecate
    keys: dict[str, jwt.PyJWK] = field(default_factory=dict)
    fetched_at: float | None = None
    # None daca ultima incercare a reusit
    failed_at: float | None = None

    def is_usable(self, now: float) -> bool:
        return self.fetched_at is not None and now - self.fetched_at < MAX_STALE_SECONDS

    def needs_refresh(self, kid: str, now: float) -> bool:
        if self.failed_at is not None and now - self.failed_at < RETRY_SECONDS:
            return False
        if self.fetched_at is None:
            return True
        max_age = FRESH_SECONDS if kid in self.keys else MIN_REFRESH_SECONDS
        return now - self.fetched_at >= max_age


def _parse_key(data) -> jwt.PyJWK | None:
    # None = cheie pe care nu o folosim
    if not isinstance(data, dict) or data.get("kty") != "RSA":
        return None
    if data.get("use") not in (None, "sig") or data.get("alg") not in (None, "RS256"):
        return None
    kid = data.get("kid")
    if not isinstance(kid, str) or not kid:
        return None
    # "d" apare doar in cheile private, care nu au ce cauta intr-un JWKS public
    if "d" in data:
        return None
    try:
        key = jwt.PyJWK(data, algorithm="RS256")
    except jwt.PyJWTError:
        return None
    return key if key.key.key_size >= MIN_KEY_BITS else None


def _parse_keys(data) -> dict[str, jwt.PyJWK]:
    items = data.get("keys") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return {}
    parsed = [_parse_key(item) for item in items]
    return {key.key_id: key for key in parsed if key is not None}


class JwksClient:
    def __init__(self, url: str, transport: httpx.BaseTransport | None = None,
                 clock: Callable[[], float] = time.monotonic):
        try:
            parsed = httpx.URL(url)
        except httpx.InvalidURL as error:
            raise ValueError("The JWKS URL is not valid.") from error
        # prin http simplu cineva din retea ar putea inlocui cheile
        is_local_http = parsed.scheme == "http" and parsed.host in LOCAL_HOSTS
        if not is_local_http and not (parsed.scheme == "https" and parsed.host):
            raise ValueError("The JWKS URL must use https (http is allowed only for localhost).")

        self._url = url
        self._transport = transport
        self._clock = clock
        self._lock = threading.Lock()
        self._waiting = threading.BoundedSemaphore(MAX_WAITING_REQUESTS)
        self._state = _State()

    def get_key(self, kid: str) -> jwt.PyJWK:
        state, now = self._state, self._clock()
        if state.needs_refresh(kid, now):
            # cine are deja o cheie buna nu asteapta descarcarea pornita de alt fir
            if kid in state.keys and state.is_usable(now):
                self._refresh_if_needed(kid, wait=False)
            elif self._waiting.acquire(blocking=False):
                try:
                    self._refresh_if_needed(kid, wait=True)
                finally:
                    self._waiting.release()
            else:
                raise KeysUnavailableError("Too many requests are waiting for the signing keys.")

        state = self._state
        if not state.is_usable(self._clock()):
            raise KeysUnavailableError("The signing keys are not available.")
        if kid in state.keys:
            return state.keys[kid]
        if state.failed_at is not None:
            # poate fi o cheie noua pe care inca nu am putut-o descarca
            raise KeysUnavailableError("The signing keys could not be refreshed.")
        raise TokenRejectedError("The token was signed with an unknown key.")

    def _refresh_if_needed(self, kid: str, wait: bool) -> None:
        if not self._lock.acquire(blocking=wait):
            return
        try:
            # cat am asteptat, alt fir poate sa fi terminat deja descarcarea
            if self._state.needs_refresh(kid, self._clock()):
                self._refresh()
        finally:
            self._lock.release()

    def _refresh(self) -> None:
        # se apeleaza doar cu lock-ul luat
        keys = self._download()
        now = self._clock()
        if keys:
            self._state = _State(keys=keys, fetched_at=now)
        else:
            self._state = replace(self._state, failed_at=now)

    def _download(self) -> dict[str, jwt.PyJWK]:
        # dictionar gol = descarcare esuata
        try:
            with httpx.Client(transport=self._transport, timeout=TIMEOUT_SECONDS,
                              follow_redirects=False,
                              headers={"User-Agent": "AstroAlert"}) as client:
                response = client.get(self._url)
            if response.status_code != 200:
                logger.warning("JWKS request failed: HTTP status %s", response.status_code)
                return {}
            data = response.json()
        # RecursionError: JSON imbricat excesiv
        except (httpx.HTTPError, ValueError, RecursionError) as error:
            logger.warning("JWKS request failed: %s", type(error).__name__)
            return {}

        keys = _parse_keys(data)
        if not keys:
            logger.warning("JWKS response has no usable RSA signing key")
        return keys
