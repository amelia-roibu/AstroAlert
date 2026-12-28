# CORS: doar interfata web configurata poate citi raspunsurile API-ului din browser
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.main
from app.core.cors import check_web_origin, enable_cors

ORIGIN = "http://127.0.0.1:5173"
PROJECT = Path(__file__).resolve().parents[1]
# origini care seamana cu cea permisa, dar sunt alte site-uri pentru browser
FOREIGN = ["http://127.0.0.1:5174", "https://127.0.0.1:5173", "http://localhost:5173", "http://127.0.0.1",
           "http://127.0.0.1:5173.evil.example", "https://evil.example", "null"]


@pytest.fixture
def web_api():
    # aceleasi rute ca in aplicatie, cu CORS pornit; aplicatia comuna ramane neschimbata
    api = FastAPI()
    enable_cors(api, ORIGIN)
    api.router.routes.extend(app.main.app.router.routes)
    return TestClient(api)


def preflight(client, method, origin=ORIGIN, headers="authorization,content-type"):
    return client.options("/api/subscriptions", headers={
        "Origin": origin, "Access-Control-Request-Method": method, "Access-Control-Request-Headers": headers})


def cors_headers(response) -> set[str]:
    return {name for name in response.headers if name.startswith("access-control-")}


@pytest.mark.parametrize("method", ["GET", "POST", "PATCH", "DELETE"])
def test_the_web_interface_may_send_every_api_method(web_api, method):
    response = preflight(web_api, method)
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == ORIGIN
    assert method in response.headers["access-control-allow-methods"].split(", ")
    allowed = response.headers["access-control-allow-headers"].lower().split(", ")
    assert {"authorization", "content-type"} <= set(allowed)


def test_every_method_of_the_api_is_allowed():
    used = {method.upper() for item in app.main.app.openapi()["paths"].values() for method in item}
    assert used == {"GET", "POST", "PATCH", "DELETE"}


@pytest.mark.parametrize("method, headers", [("PUT", "authorization"), ("GET", "x-other")])
def test_other_methods_and_headers_are_refused(web_api, method, headers):
    assert preflight(web_api, method, headers=headers).status_code == 400


@pytest.mark.parametrize("origin", FOREIGN)
def test_other_origins_get_no_permission(web_api, origin):
    assert preflight(web_api, "GET", origin).status_code == 400
    for response in (preflight(web_api, "GET", origin), web_api.get("/health", headers={"Origin": origin})):
        assert "access-control-allow-origin" not in response.headers


@pytest.mark.parametrize("call, status", [
    (lambda client, headers: client.get("/health", headers=headers), 200),
    (lambda client, headers: client.get("/api/me", headers=headers), 503),  # AUTH_* lipsesc in teste
    (lambda client, headers: client.post("/api/unsubscribe", json={"token": "x"}, headers=headers), 400),
    (lambda client, headers: client.get("/api/neo?start_date=x", headers=headers), 422),
    (lambda client, headers: client.get("/missing", headers=headers), 404),
], ids=["200", "503", "400", "422", "404"])
def test_the_web_interface_can_read_answers_and_errors(web_api, call, status):
    response = call(web_api, {"Origin": ORIGIN})
    assert (response.status_code, response.headers["access-control-allow-origin"]) == (status, ORIGIN)
    assert response.headers["vary"] == "Origin"


def test_cookies_are_never_allowed(web_api):
    for response in (preflight(web_api, "GET"), web_api.get("/health", headers={"Origin": ORIGIN})):
        assert "access-control-allow-credentials" not in response.headers


def test_a_request_without_origin_works_as_before(web_api):
    response = web_api.get("/health")
    assert response.status_code == 200 and not cors_headers(response)


def test_cors_is_off_without_a_web_origin():
    # aplicatia din teste nu are WEB_ORIGIN (conftest.py)
    client = TestClient(app.main.app)
    assert preflight(client, "GET").status_code == 405
    assert not cors_headers(client.get("/health", headers={"Origin": ORIGIN}))


@pytest.mark.parametrize("origin", [ORIGIN, "http://localhost:5173", "http://[::1]:5173", "http://localhost",
                                    "https://astroalert.example", "https://xn--astroaler-ymd.example", "https://[2001:db8::1]",
                                    "https://astroalert.example:8443"])
def test_valid_web_origins(origin):
    assert check_web_origin(origin) == origin


@pytest.mark.parametrize("origin", [
    "*", "null", "127.0.0.1:5173", "localhost", "//127.0.0.1:5173", "ftp://127.0.0.1", "file://",
    f"{ORIGIN}/", f"{ORIGIN}/app", f"{ORIGIN}?a=1", f"{ORIGIN}#a", f" {ORIGIN}", f"{ORIGIN} ", f"{ORIGIN}\n",
    f"{ORIGIN},https://other.example", "http://user:pass@127.0.0.1:5173", "HTTP://127.0.0.1:5173",
    "http://LOCALHOST:5173", "http://127.0.0.1:0", "http://127.0.0.1:99999", "http://127.0.0.1:x", "http://127.0.0.1:",
    "http://127.0.0.1:05173", "http://localhost:80", "https://astroalert.example:443", "https://*.example",
    "http://astroalert.example", "https://astroalerț.example", "http://[::1", "https://",
    "https://one.example,two.example", "https://one two.example", "https://one.example;x", "https://one\\two", "https://.",
    "https://one..example", "https://[2001:0db8::1]", "https://[v1.a:b]"])
def test_other_values_are_refused(origin):
    with pytest.raises(ValueError, match="^WEB_ORIGIN must"):
        check_web_origin(origin)


@pytest.mark.parametrize("origin, expected", [(ORIGIN, ORIGIN), ("", "None"), ("*", "WEB_ORIGIN must be a single address")])
def test_the_setting_reaches_the_real_application(origin, expected):
    # proces separat: configurarea este citita la import
    code = ("from fastapi.testclient import TestClient; from app.main import app; "
            f"print(TestClient(app).get('/health', headers={{'Origin': '{ORIGIN}'}})"
            ".headers.get('access-control-allow-origin'))")
    result = subprocess.run([sys.executable, "-c", code], cwd=PROJECT, env={**os.environ, "WEB_ORIGIN": origin},
                            capture_output=True, text=True)
    if origin == "*":
        assert result.returncode != 0 and expected in result.stderr
    else:
        assert (result.returncode, result.stdout.strip()) == (0, expected), result.stderr
