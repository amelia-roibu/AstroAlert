# unelte comune pentru testele de autentificare: chei RSA generate la rulare, token-uri
# construite manual si un endpoint JWKS fals. token-urile nu sunt create cu PyJWT, pentru ca
# el refuza exact cazurile de atac pe care vrem sa le testam (HS256 cu cheia publica, kid numeric)

import base64
import hashlib
import hmac
import json
import time
from functools import cache

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from app.auth.jwks import JwksClient
from app.auth.tokens import TokenValidator

ISSUER = "https://identity.example.test/tenant/v2.0"
AUDIENCE = "api://astroalert-tests"
JWKS_URL = "https://identity.example.test/keys"
OID = "3f2b8c1e-9a4d-4e6f-8b7a-1c2d3e4f5a6b"
OTHER_OID = "a1b2c3d4-0000-4111-8222-333344445555"

# marcheaza un claim sau un camp care trebuie sa lipseasca (None inseamna null in JSON)
MISSING = object()


def without_missing(values: dict) -> dict:
    return {name: value for name, value in values.items() if value is not MISSING}


@cache
def private_key(name: str = "main") -> rsa.RSAPrivateKey:
    # o singura generare pe sesiune pentru fiecare nume; cheile nu ajung niciodata pe disc
    return rsa.generate_private_key(public_exponent=65537, key_size=1024 if name == "short" else 2048)


def public_pem(name: str = "main") -> bytes:
    return private_key(name).public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def int_to_b64url(value: int) -> str:
    return b64url(value.to_bytes((value.bit_length() + 7) // 8, "big"))


def jwk(kid: str = "main", key: str | None = None, **overrides) -> dict:
    # cheia publica in forma JWKS; implicit, kid-ul este si numele perechii de chei
    numbers = private_key(key or kid).public_key().public_numbers()
    return without_missing({"kty": "RSA", "use": "sig", "alg": "RS256", "kid": kid,
                            "n": int_to_b64url(numbers.n), "e": int_to_b64url(numbers.e), **overrides})


def private_jwk(kid: str) -> dict:
    # cheia privata completa, publicata din greseala
    numbers = private_key(kid).private_numbers()
    parts = {"d": numbers.d, "p": numbers.p, "q": numbers.q,
             "dp": numbers.dmp1, "dq": numbers.dmq1, "qi": numbers.iqmp}
    return jwk(kid, **{name: int_to_b64url(value) for name, value in parts.items()})


def sign(alg: str, key: str, message: bytes) -> bytes:
    if alg == "none":
        return b""
    if alg == "HS256":
        # atacul de confuzie: cheia publica, cunoscuta de oricine, folosita ca secret HMAC
        return hmac.new(public_pem(key), message, hashlib.sha256).digest()
    if alg == "PS256":
        pss = padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=32)
        return private_key(key).sign(message, pss, hashes.SHA256())
    digest = {"RS384": hashes.SHA384, "RS512": hashes.SHA512}.get(alg, hashes.SHA256)
    return private_key(key).sign(message, padding.PKCS1v15(), digest())


def raw_token(header: bytes, payload: bytes, alg: str = "RS256", key: str = "main") -> str:
    message = f"{b64url(header)}.{b64url(payload)}"
    return f"{message}.{b64url(sign(alg, key, message.encode('ascii')))}"


def make_claims(**overrides) -> dict:
    now = int(time.time())
    return without_missing({"iss": ISSUER, "aud": AUDIENCE, "iat": now, "nbf": now, "exp": now + 600,
                            "oid": OID, "email": "ana@example.com", "roles": ["User"], **overrides})


def make_token(*, key: str = "main", alg: str = "RS256", header: dict | None = None, **claims) -> str:
    # semneaza cu algoritmul alg; header poate suprascrie sau elimina campuri din antet
    full_header = without_missing({"typ": "JWT", "alg": alg, "kid": key, **(header or {})})
    return raw_token(json.dumps(full_header).encode(), json.dumps(make_claims(**claims)).encode(), alg, key)


class FakeClock:
    def __init__(self, now: float = 1000.0):
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class FakeJwks:
    # endpoint-ul JWKS: numara cererile si poate fi "stricat" prin failure
    def __init__(self, *keys: dict):
        self.keys = list(keys)
        self.requests: list[httpx.Request] = []
        # o exceptie de ridicat, un raspuns httpx sau None (functioneaza normal)
        self.failure: Exception | httpx.Response | None = None
        # apelata in timpul cererii, pentru testele cu fire de executie
        self.on_request = lambda: None

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        self.on_request()
        if isinstance(self.failure, Exception):
            raise self.failure
        if self.failure is not None:
            # un raspuns nou de fiecare data, pentru ca httpx il inchide dupa citire
            return httpx.Response(self.failure.status_code, headers=self.failure.headers,
                                  content=self.failure.content)
        return httpx.Response(200, json={"keys": self.keys})

    @property
    def fetches(self) -> int:
        return len(self.requests)

    def client(self, clock: FakeClock | None = None) -> JwksClient:
        return JwksClient(JWKS_URL, transport=httpx.MockTransport(self.handle), clock=clock or FakeClock())

    def validator(self, clock: FakeClock | None = None) -> TokenValidator:
        return TokenValidator(issuer=ISSUER, audience=AUDIENCE, jwks=self.client(clock))
