# furnizorul local de identitate: absent in afara modului de dezvoltare, accesibil doar de
# pe acelasi calculator, iar token-urile lui trec prin validarea folosita si pentru Entra

import base64
import hashlib
import inspect
import json
import logging
import os
import re
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.auth.dependencies import get_token_validator, require_role
from app.auth.errors import TokenRejectedError
from app.auth.jwks import JwksClient
from app.auth.tokens import TokenValidator
from app.core import config
from app.database.connection import Base, get_db
from app.dev_identity import router as provider
from app.dev_identity.keys import SigningKeyError, load_or_create_signing_key
from app.models import User
from app.routers.me import router as me_router
from test_env_file import PROJECT_ROOT, project_copy, run_python  # noqa: F401 (fixture)

PASSWORD = "parolă-de-test-7f3a"
ISSUER = "http://127.0.0.1:8000/dev/identity"
SETTINGS = {"DEV_IDENTITY_PASSWORD": PASSWORD, "AUTH_ISSUER": ISSUER,
            "AUTH_AUDIENCE": "astroalert-api", "AUTH_JWKS_URL": f"{ISSUER}/jwks"}
NOT_CONFIGURED = (503, {"detail": "Development identity provider is not configured"})
WRONG_CREDENTIALS = (401, {"detail": "Invalid username or password"})
LOCAL_URL = "http://127.0.0.1:8000"
LOCAL_ONLY = (403, {"detail": "Only local requests are allowed"})


def seen(response) -> tuple:
    return response.status_code, response.json()


# aplicatia de test: furnizorul, /api/me si o ruta doar pentru admin

@pytest.fixture
def key_file(tmp_path):
    return tmp_path / "identity" / "signing-key.pem"


@pytest.fixture
def configure(monkeypatch, key_file):
    def apply(**settings):
        for name, value in {**SETTINGS, "DEV_IDENTITY_KEY_FILE": key_file, **settings}.items():
            monkeypatch.setattr(config, name, value)
        provider._load_key.cache_clear()

    apply()
    yield apply
    provider._load_key.cache_clear()


@pytest.fixture
def session_factory(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'identity.db'}")
    Base.metadata.create_all(bind=engine)
    yield sessionmaker(bind=engine, autoflush=False, autocommit=False)
    engine.dispose()


@pytest.fixture
def application(configure, session_factory):
    application = FastAPI()
    application.include_router(provider.router)
    application.include_router(me_router)

    @application.get("/admin")
    def admin_only(user=Depends(require_role("Admin"))):
        return {"oid": user.entra_object_id}

    def override_get_db():
        with session_factory() as db:
            yield db

    application.dependency_overrides[get_db] = override_get_db
    return application


@pytest.fixture
def client(application):
    return TestClient(application, base_url=LOCAL_URL, client=("127.0.0.1", 50000))


@pytest.fixture
def validator(application, client):
    # clasele reale din #24; doar transportul HTTP duce la aplicatia de test
    def handle(request: httpx.Request) -> httpx.Response:
        response = client.get(request.url.path)
        return httpx.Response(response.status_code, content=response.content)

    token_validator = TokenValidator(issuer=SETTINGS["AUTH_ISSUER"], audience=SETTINGS["AUTH_AUDIENCE"],
                                     jwks=JwksClient(SETTINGS["AUTH_JWKS_URL"],
                                                     transport=httpx.MockTransport(handle)))
    application.dependency_overrides[get_token_validator] = lambda: token_validator
    return token_validator


def login(client, username="user", password=PASSWORD):
    return client.post("/dev/identity/login", json={"username": username, "password": password})


def bearer(client, username) -> dict:
    return {"Authorization": f"Bearer {login(client, username).json()['access_token']}"}


# login si validarea token-ului cu codul din app/auth

def test_login_response(client):
    response = login(client)
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    body = response.json()
    assert set(body) == {"access_token", "token_type", "expires_in"}
    assert (body["token_type"], body["expires_in"]) == ("Bearer", 3600)


@pytest.mark.parametrize("username, role, admin_status", [
    ("user", "User", 403), ("user2", "User", 403), ("admin", "Admin", 200)])
def test_identity_and_role_reach_the_api(client, validator, session_factory, username, role, admin_status):
    headers = bearer(client, username)

    assert seen(client.get("/api/me", headers=headers)) == (
        200, {"email": f"{username}@example.test", "roles": [role]})
    assert client.get("/admin", headers=headers).status_code == admin_status
    with session_factory() as db:
        assert db.scalars(select(User.entra_object_id)).all() == [provider.USERS[username].oid]


def test_token_claims(client):
    before = int(time.time())
    token = login(client, "admin").json()["access_token"]
    claims = jwt.decode(token, options={"verify_signature": False})

    issued_at = claims["iat"]
    assert before <= issued_at <= time.time()
    # fara idtyp: comportamentul real Entra se verifica in #49
    assert claims == {"iss": ISSUER, "aud": "astroalert-api", "iat": issued_at, "nbf": issued_at,
                      "exp": issued_at + 3600, "oid": provider.USERS["admin"].oid,
                      "email": "admin@example.test", "roles": ["Admin"], "scp": "access_as_user"}


def test_users_have_distinct_identities():
    assert len({user.oid for user in provider.USERS.values()}) == len(provider.USERS) == 3


def test_changed_expired_and_foreign_tokens_are_rejected(client, validator, monkeypatch, tmp_path):
    token = login(client).json()["access_token"]
    header, payload, signature = token.split(".")
    claims = {**jwt.decode(token, options={"verify_signature": False}), "roles": ["Admin"]}
    forged_payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    foreign_key = load_or_create_signing_key(tmp_path / "other" / "key.pem").private_key
    foreign = jwt.encode(claims, foreign_key, "RS256", headers={"kid": jwt.get_unverified_header(token)["kid"]})
    now = time.time()
    with monkeypatch.context() as patch:
        patch.setattr(provider.time, "time", lambda: now - 3600 - 120)
        expired = login(client).json()["access_token"]

    assert validator.validate(token).roles == {"User"}
    for bad_token, reason in ((f"{header}.{forged_payload}.{signature}", "signature"), (foreign, "signature"),
                              (expired, "expired")):
        with pytest.raises(TokenRejectedError, match=reason):
            validator.validate(bad_token)


# credentiale gresite

@pytest.mark.parametrize("username, password", [
    ("user", "wrong"), ("user", ""), ("user", PASSWORD + " "), ("nobody", PASSWORD), ("nobody", "wrong"),
    ("User", PASSWORD), ("", PASSWORD), ("user", "\ud800")])
def test_wrong_credentials_get_the_same_answer(client, username, password):
    body = json.dumps({"username": username, "password": password})
    response = client.post("/dev/identity/login", content=body, headers={"Content-Type": "application/json"})
    assert seen(response) == WRONG_CREDENTIALS


def test_password_is_compared_even_for_an_unknown_user(client, monkeypatch):
    compared = []
    original = provider.hmac.compare_digest
    monkeypatch.setattr(provider.hmac, "compare_digest", lambda a, b: compared.append(1) or original(a, b))
    login(client, "nobody")
    login(client, "user", "wrong")
    assert len(compared) == 2


@pytest.mark.parametrize("body", [{"password": PASSWORD}, {"username": "user", "password": [PASSWORD]},
                                  PASSWORD, None], ids=["no username", "list", "text", "null"])
def test_invalid_body_does_not_echo_the_password(client, body):
    assert seen(client.post("/dev/identity/login", json=body)) == (422, {"detail": "Invalid request body"})


# doar cereri de pe acelasi calculator

REMOTE_CLIENTS = [("192.168.1.20", 50000), ("10.0.0.5", 1), ("127.0.0.2", 1), ("::ffff:192.168.1.20", 1),
                  ("testclient", 1), None]


@pytest.mark.parametrize("address", REMOTE_CLIENTS, ids=str)
def test_other_computers_are_refused(application, key_file, address):
    remote = TestClient(application, base_url=LOCAL_URL, client=address)
    assert seen(login(remote)) == LOCAL_ONLY
    # refuzul vine inaintea citirii corpului cererii si a cheii
    assert seen(remote.post("/dev/identity/login", content=b"not json")) == LOCAL_ONLY
    assert seen(remote.get("/dev/identity/jwks")) == LOCAL_ONLY
    assert not key_file.exists()


def test_ipv6_loopback_is_accepted(application):
    assert login(TestClient(application, base_url="http://[::1]:8000", client=("::1", 50000))).status_code == 200


@pytest.mark.parametrize("header", ["Forwarded", "X-Forwarded-For", "X-Real-IP"])
def test_proxied_requests_are_refused(client, header):
    # cu FORWARDED_ALLOW_IPS=* un antet fals ar face orice client sa para local
    assert seen(client.get("/dev/identity/jwks", headers={header: "127.0.0.1"})) == LOCAL_ONLY


@pytest.mark.parametrize("host", ["evil.test", "127.0.0.1.evil.test", "127.0.0.1@evil.test", "192.168.1.20:8000",
                                  "[bad", ""])
def test_other_host_names_are_refused(client, host):
    # DNS rebinding: cererea vine de pe acest calculator, dar in numele altui site
    assert seen(client.get("/dev/identity/jwks", headers={"Host": host})) == LOCAL_ONLY


@pytest.mark.parametrize("host", ["localhost:8000", "LOCALHOST", "[::1]:8000", "127.0.0.1"])
def test_local_host_names_are_accepted(client, host):
    assert client.get("/dev/identity/jwks", headers={"Host": host}).status_code == 200


def test_jwks_does_not_need_a_worker_thread():
    # cererile care asteapta cheile ocupa fire de executie din acelasi server
    assert inspect.iscoroutinefunction(provider.get_jwks)


# configurare

BAD_SETTINGS = [
    {"DEV_IDENTITY_PASSWORD": None}, {"AUTH_ISSUER": None}, {"AUTH_AUDIENCE": None}, {"AUTH_JWKS_URL": None},
    # setarile Entra, ramase langa APP_ENV=development
    {"AUTH_ISSUER": "https://tenant.ciamlogin.com/id/v2.0", "AUTH_JWKS_URL": "https://tenant.ciamlogin.com/keys"},
    {"AUTH_ISSUER": "http://evil.test/dev/identity", "AUTH_JWKS_URL": "http://evil.test/dev/identity/jwks"},
    {"AUTH_ISSUER": "http://127.0.0.1@evil.test/dev/identity",
     "AUTH_JWKS_URL": "http://127.0.0.1@evil.test/dev/identity/jwks"},
    {"AUTH_ISSUER": "http://[bad/dev/identity"}, {"AUTH_ISSUER": ISSUER + "/"},
    {"AUTH_JWKS_URL": "https://tenant.ciamlogin.com/keys"},
]


@pytest.mark.parametrize("settings", BAD_SETTINGS, ids=lambda s: "+".join(f"{k}={v}" for k, v in s.items()))
def test_wrong_configuration_issues_no_token(configure, client, key_file, caplog, settings):
    configure(**settings)
    assert seen(login(client)) == NOT_CONFIGURED
    assert seen(client.get("/dev/identity/jwks")) == NOT_CONFIGURED
    assert next(iter(settings)) in caplog.text
    assert not key_file.exists()


# cheia

def pem(private_key, password: bytes | None = None) -> bytes:
    encryption = serialization.BestAvailableEncryption(password) if password else serialization.NoEncryption()
    return private_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, encryption)


def test_jwks_contains_only_the_public_key(client, key_file):
    [key] = client.get("/dev/identity/jwks").json()["keys"]
    assert set(key) == {"kty", "use", "alg", "kid", "n", "e"}
    assert (key["kty"], key["use"], key["alg"]) == ("RSA", "sig", "RS256")

    numbers = serialization.load_pem_private_key(key_file.read_bytes(), None).public_key().public_numbers()
    assert int.from_bytes(base64.urlsafe_b64decode(key["n"] + "==")) == numbers.n
    # amprenta RFC 7638, calculata independent
    digest = hashlib.sha256(f'{{"e":"{key["e"]}","kty":"RSA","n":"{key["n"]}"}}'.encode()).digest()
    assert key["kid"] == base64.urlsafe_b64encode(digest).decode().rstrip("=")


def test_key_is_kept_between_starts(key_file):
    first = load_or_create_signing_key(key_file)
    content = key_file.read_bytes()
    assert load_or_create_signing_key(key_file).kid == first.kid
    assert key_file.read_bytes() == content
    assert first.private_key.key_size == 2048


def test_simultaneous_first_uses_share_one_key(client):
    with ThreadPoolExecutor(8) as pool:
        responses = list(pool.map(lambda _: login(client), range(8)))
    assert len({jwt.get_unverified_header(r.json()["access_token"])["kid"] for r in responses}) == 1


def test_key_created_by_another_process_is_used(key_file, monkeypatch, tmp_path):
    other = load_or_create_signing_key(tmp_path / "other" / "key.pem")
    generate = rsa.generate_private_key

    def slow_generate(**options):
        # celalalt proces isi scrie cheia cat timp o generam pe a noastra
        key_file.write_bytes(pem(other.private_key))
        key_file.chmod(0o600)
        return generate(**options)

    monkeypatch.setattr(rsa, "generate_private_key", slow_generate)
    assert load_or_create_signing_key(key_file).kid == other.kid


INVALID_KEYS = {
    "empty": lambda: b"",
    "corrupt": lambda: b"-----BEGIN PRIVATE KEY-----\nsecret-content\n-----END PRIVATE KEY-----\n",
    "encrypted": lambda: pem(rsa.generate_private_key(65537, 2048), b"x"),
    "too short": lambda: pem(rsa.generate_private_key(65537, 1024)),
    "not RSA": lambda: pem(ec.generate_private_key(ec.SECP256R1())),
}


@pytest.mark.parametrize("content", INVALID_KEYS.values(), ids=INVALID_KEYS.keys())
def test_invalid_key_is_reported_and_never_replaced(client, key_file, caplog, content):
    data = content()
    key_file.parent.mkdir()
    key_file.write_bytes(data)
    key_file.chmod(0o600)

    assert seen(login(client)) == NOT_CONFIGURED
    assert seen(client.get("/dev/identity/jwks")) == NOT_CONFIGURED
    assert key_file.read_bytes() == data
    assert str(key_file) in caplog.text and "secret-content" not in caplog.text

    # dupa stergerea fisierului, furnizorul isi revine
    key_file.unlink()
    assert login(client).status_code == 200


def test_unreadable_key_is_reported(key_file):
    key_file.mkdir(parents=True)
    with pytest.raises(SigningKeyError):
        load_or_create_signing_key(key_file)


def test_key_is_published_only_when_complete(key_file, monkeypatch):
    link = os.link

    def checked_link(source, target):
        assert not key_file.exists()
        serialization.load_pem_private_key(source.read_bytes(), None)
        link(source, target)

    monkeypatch.setattr(os, "link", checked_link)
    load_or_create_signing_key(key_file)
    assert list(key_file.parent.iterdir()) == [key_file]


def test_failed_write_leaves_no_files(key_file, monkeypatch):
    def full_disk(source, target):
        raise OSError("disk full")

    monkeypatch.setattr(os, "link", full_disk)
    with pytest.raises(SigningKeyError):
        load_or_create_signing_key(key_file)
    assert list(key_file.parent.iterdir()) == []


@pytest.mark.skipif(os.name != "posix", reason="Windows uses ACLs, not mode bits")
def test_key_must_be_private_on_posix(key_file):
    load_or_create_signing_key(key_file)
    assert key_file.stat().st_mode & 0o777 == 0o600
    assert key_file.parent.stat().st_mode & 0o777 == 0o700
    for mode in (0o640, 0o604):
        key_file.chmod(mode)
        with pytest.raises(SigningKeyError, match="chmod 600"):
            load_or_create_signing_key(key_file)


@pytest.mark.skipif(os.name != "nt", reason="Windows ACLs")
def test_new_key_folder_is_private_on_windows(tmp_path, key_file):
    # grupul Users (prin SID, numele depinde de limba sistemului) primeste acces la folderul
    # parinte, mostenit de tot ce se creeaza obisnuit in el
    users = "*S-1-5-32-545"
    subprocess.run(["icacls", str(tmp_path), "/grant", f"{users}:(OI)(CI)R"], capture_output=True, check=True)
    ordinary_file = tmp_path / "ordinary.txt"
    ordinary_file.touch()
    load_or_create_signing_key(key_file)

    def users_have_access(path) -> bool:
        result = subprocess.run(["icacls", str(path), "/findsid", users], capture_output=True, text=True)
        return path.name in result.stdout

    assert users_have_access(ordinary_file)
    assert not users_have_access(key_file)


def test_key_folder_is_ignored_by_git():
    path = config.PROJECT_ROOT / ".dev-identity" / "signing-key.pem"
    result = subprocess.run(["git", "check-ignore", str(path)], cwd=PROJECT_ROOT, capture_output=True)
    assert result.returncode == 0


# loguri

def test_logs_contain_no_secrets(client, validator, key_file, caplog):
    with caplog.at_level(logging.DEBUG):
        token = login(client, "admin").json()["access_token"]
        client.get("/api/me", headers={"Authorization": f"Bearer {token}"})
        login(client, "user", "wrong-secret")
        client.post("/dev/identity/login", json={"password": PASSWORD})
        client.get("/dev/identity/jwks", headers={"X-Forwarded-For": "1.2.3.4"})
    assert caplog.records
    key_lines = key_file.read_text().splitlines()[1:-1]
    for secret in (PASSWORD, "wrong-secret", *token.split("."), *key_lines):
        assert secret not in caplog.text


# aplicatia reala, in procese separate

DESCRIBE_APP = """
import json, sys
from fastapi.testclient import TestClient
from app.main import app
client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 1))
print(json.dumps({
    "login": client.post("/dev/identity/login", json={"username": "admin", "password": "x"}).status_code,
    "jwks": client.get("/dev/identity/jwks").status_code,
    "documented": any("/dev/" in path for path in app.openapi()["paths"]),
    "imported": any(name.startswith("app.dev_identity") for name in sys.modules)}))
"""
ENVIRONMENT = {**SETTINGS, "DEV_IDENTITY_PASSWORD": "x"}


def describe_app(root, **variables) -> dict:
    return json.loads(run_python(root, "-c", DESCRIBE_APP, **ENVIRONMENT, **variables))


@pytest.mark.parametrize("app_env", [None, "", "production", "Development", "dev", "development2"])
def test_provider_is_absent_outside_development(project_copy, app_env):
    variables = {} if app_env is None else {"APP_ENV": app_env}
    assert describe_app(project_copy, **variables) == {
        "login": 404, "jwks": 404, "documented": False, "imported": False}
    assert not (project_copy / ".dev-identity").exists()


def test_provider_is_present_in_development(project_copy):
    assert describe_app(project_copy, APP_ENV="development") == {
        "login": 200, "jwks": 200, "documented": True, "imported": True}
    assert (project_copy / ".dev-identity" / "signing-key.pem").exists()


def test_env_example_does_not_enable_the_provider(project_copy):
    (project_copy / ".env").write_bytes((project_copy / ".env.example").read_bytes())
    assert run_python(project_copy, "-c", "from app.core import config; print(config.APP_ENV)") == "None"


def test_auth_package_does_not_depend_on_the_provider():
    for path in (PROJECT_ROOT / "app" / "auth").glob("*.py"):
        assert "dev_identity" not in path.read_text(encoding="utf-8")


# server real: JWKS descarcat prin HTTP, repornire, ascultare pe toate interfetele

def local_network_address() -> str | None:
    # adresa proprie, alta decat loopback; connect pe UDP nu trimite nimic in retea
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("192.0.2.1", 9))
        except OSError:
            return None
        address = probe.getsockname()[0]
    return None if address.startswith("127.") else address


class Server:
    def __init__(self, root, port: int):
        self.url, self.log_file = f"http://127.0.0.1:{port}", root / "server.log"
        issuer = f"{self.url}/dev/identity"
        environment = {**os.environ, "APP_ENV": "development", "DEV_IDENTITY_PASSWORD": PASSWORD,
                       "AUTH_ISSUER": issuer, "AUTH_AUDIENCE": "astroalert-api", "PYTHONUTF8": "1",
                       "AUTH_JWKS_URL": f"{issuer}/jwks", "DATABASE_URL": ""}
        environment.pop("PYTHONPATH", None)
        with self.log_file.open("ab") as log:
            self.process = subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", str(port),
                 "--log-level", "debug"], cwd=root, env=environment, stdout=log, stderr=log)

    def __enter__(self):
        for _ in range(300):
            try:
                httpx.get(f"{self.url}/health", timeout=1)
                return self
            except httpx.HTTPError:
                assert self.process.poll() is None, self.log_file.read_text(encoding="utf-8")
                time.sleep(0.1)
        self.process.kill()
        raise AssertionError("the server did not start")

    def __exit__(self, *error):
        self.process.terminate()
        self.process.wait(10)

    def me(self, token: str) -> tuple:
        return seen(httpx.get(f"{self.url}/api/me", headers={"Authorization": f"Bearer {token}"}, timeout=10))


def test_real_server_login_restart_and_remote_requests(project_copy):
    run_python(project_copy, "-m", "alembic", "upgrade", "head")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    expected = (200, {"email": "admin@example.test", "roles": ["Admin"]})
    credentials = {"username": "admin", "password": PASSWORD}

    with Server(project_copy, port) as server:
        token = httpx.post(f"{server.url}/dev/identity/login", json=credentials, timeout=10).json()["access_token"]
        assert server.me(token) == expected

        address = local_network_address()
        if address is not None:
            # Host local, ca refuzul sa vina din adresa clientului
            local_host = {"Host": f"127.0.0.1:{port}"}
            remote = f"http://{address}:{port}"
            # serverul este accesibil din retea, dar furnizorul nu
            assert httpx.get(f"{remote}/health", timeout=10).status_code == 200
            for headers in (local_host, {**local_host, "X-Forwarded-For": "127.0.0.1"}):
                assert seen(httpx.post(f"{remote}/dev/identity/login", json=credentials, headers=headers,
                                       timeout=10)) == LOCAL_ONLY
                assert seen(httpx.get(f"{remote}/dev/identity/jwks", headers=headers, timeout=10)) == LOCAL_ONLY

    with Server(project_copy, port) as server:
        assert server.me(token) == expected

    log = server.log_file.read_text(encoding="utf-8")
    assert re.search(r"/dev/identity/login.* 200", log)
    key_lines = (project_copy / ".dev-identity" / "signing-key.pem").read_text().splitlines()[1:-1]
    for secret in (PASSWORD, *token.split("."), *key_lines):
        assert secret not in log
    if address is None:
        pytest.skip("no network address: the refusal of remote requests was not tested on a real server")
