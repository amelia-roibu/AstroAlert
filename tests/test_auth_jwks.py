# cache-ul cheilor publice: cand se descarca, cat timp se folosesc cheile vechi si ce se
# intampla cand endpoint-ul JWKS nu raspunde. timpul este simulat, nu se asteapta nimic real

import logging
import threading
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

import httpx
import pytest

from app.auth.errors import KeysUnavailableError, TokenRejectedError
from app.auth.jwks import (FRESH_SECONDS, MAX_STALE_SECONDS, MAX_WAITING_REQUESTS, MIN_REFRESH_SECONDS,
                           RETRY_SECONDS, TIMEOUT_SECONDS, JwksClient)
from auth_helpers import MISSING, FakeClock, FakeJwks, jwk, private_jwk, private_key

WAIT = 5  # secunde, doar ca un test blocat sa pice in loc sa astepte la infinit

OUTAGE = httpx.ConnectError("connection refused")


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def server():
    return FakeJwks(jwk("main"))


@pytest.fixture
def client(server, clock):
    return server.client(clock)


def modulus(key) -> int:
    return key.key.public_numbers().n


def expected_modulus(name: str) -> int:
    return private_key(name).public_key().public_numbers().n


# configurare

def test_limits_match_the_agreed_values():
    assert (FRESH_SECONDS, MAX_STALE_SECONDS, MIN_REFRESH_SECONDS, RETRY_SECONDS, TIMEOUT_SECONDS,
            MAX_WAITING_REQUESTS) == (3600, 86400, 300, 30, 5, 5)


@pytest.mark.parametrize("url", ["https://identity.example.test/keys", "http://localhost:9000/keys",
                                 "http://127.0.0.1:9000/keys", "http://[::1]:9000/keys"])
def test_accepted_urls(url):
    JwksClient(url)


@pytest.mark.parametrize("url", ["http://identity.example.test/keys", "http://localhost.evil.test/keys",
                                 "http://localhost@evil.test/keys", "http://127.0.0.1.evil.test/keys",
                                 "ftp://localhost/keys", "file:///keys.json", "identity.example.test/keys", ""])
def test_rejected_urls(url):
    with pytest.raises(ValueError):
        JwksClient(url)


def test_no_request_before_the_first_key_lookup(client, server):
    assert server.fetches == 0


def test_request_has_a_timeout(client, server):
    client.get_key("main")
    assert set(server.requests[0].extensions["timeout"].values()) == {TIMEOUT_SECONDS}


# prospetimea cheilor

def test_key_is_kept_in_memory_for_an_hour(client, server, clock):
    assert modulus(client.get_key("main")) == expected_modulus("main")
    clock.advance(FRESH_SECONDS - 1)
    client.get_key("main")
    assert server.fetches == 1

    clock.advance(1)
    client.get_key("main")
    assert server.fetches == 2
    # descarcarea reusita reporneste perioada
    clock.advance(FRESH_SECONDS - 1)
    client.get_key("main")
    assert server.fetches == 2


def test_stale_key_is_used_up_to_24_hours_during_an_outage(client, server, clock):
    client.get_key("main")
    server.failure = OUTAGE

    clock.advance(FRESH_SECONDS)
    assert modulus(client.get_key("main")) == expected_modulus("main")
    # esecul nu reporneste perioada: varsta se masoara de la ultima descarcare reusita
    clock.advance(MAX_STALE_SECONDS - FRESH_SECONDS - 1)
    client.get_key("main")
    clock.advance(1)
    with pytest.raises(KeysUnavailableError):
        client.get_key("main")


def test_too_old_keys_are_replaced_when_the_server_works(client, server, clock):
    client.get_key("main")
    clock.advance(MAX_STALE_SECONDS)
    client.get_key("main")
    assert server.fetches == 2


@pytest.mark.parametrize("had_keys", [False, True])
def test_failed_fetch_is_not_retried_for_30_seconds(client, server, clock, had_keys):
    if had_keys:
        client.get_key("main")
        clock.advance(MAX_STALE_SECONDS)
    server.failure = OUTAGE
    before = server.fetches

    for _ in range(3):
        with pytest.raises(KeysUnavailableError):
            client.get_key("main")
    clock.advance(RETRY_SECONDS - 1)
    with pytest.raises(KeysUnavailableError):
        client.get_key("main")
    assert server.fetches == before + 1

    server.failure = None
    clock.advance(1)
    client.get_key("main")
    assert server.fetches == before + 2


def test_retry_gap_also_applies_while_a_stale_key_is_used(client, server, clock):
    client.get_key("main")
    server.failure = OUTAGE
    clock.advance(FRESH_SECONDS)
    client.get_key("main")
    clock.advance(RETRY_SECONDS - 1)
    client.get_key("main")
    assert server.fetches == 2
    clock.advance(1)
    client.get_key("main")
    assert server.fetches == 3


# kid necunoscut si rotatia cheilor

def test_unknown_kid_refreshes_at_most_every_five_minutes(client, server, clock):
    with pytest.raises(TokenRejectedError):
        client.get_key("unknown")
    assert server.fetches == 1

    clock.advance(MIN_REFRESH_SECONDS - 1)
    for kid in ("unknown", "another", "third"):
        with pytest.raises(TokenRejectedError):
            client.get_key(kid)
    assert server.fetches == 1

    clock.advance(1)
    for kid in ("unknown", "another", "third"):
        with pytest.raises(TokenRejectedError):
            client.get_key(kid)
    assert server.fetches == 2


def test_new_key_is_found_and_retired_key_disappears(client, server, clock):
    client.get_key("main")
    server.keys = [jwk("next")]
    clock.advance(MIN_REFRESH_SECONDS)

    assert modulus(client.get_key("next")) == expected_modulus("next")
    with pytest.raises(TokenRejectedError):
        client.get_key("main")
    assert server.fetches == 2


def test_unknown_kid_during_an_outage_is_not_a_rejection(client, server, clock):
    client.get_key("main")
    server.failure = OUTAGE
    server.keys = [jwk("main"), jwk("next")]
    clock.advance(MIN_REFRESH_SECONDS)

    # al doilea apel este in pauza de 30 s: tot nu stim daca acea cheie exista
    for _ in range(2):
        with pytest.raises(KeysUnavailableError):
            client.get_key("next")
    assert server.fetches == 2
    client.get_key("main")

    server.failure = None
    clock.advance(RETRY_SECONDS)
    assert modulus(client.get_key("next")) == expected_modulus("next")


# raspunsuri invalide

BAD_RESPONSES = {
    "network error": OUTAGE,
    "timeout": httpx.ReadTimeout("too slow"),
    "500": httpx.Response(500, json={"keys": [jwk("main")]}),
    "404": httpx.Response(404),
    "redirect": httpx.Response(302, headers={"Location": "https://evil.example.test/keys"}),
    "bad json": httpx.Response(200, text="<html>not json</html>"),
    "invalid utf-8": httpx.Response(200, content=b'{"keys": "\xff\xfe"}'),
    "list": httpx.Response(200, json=[jwk("main")]),
    "null": httpx.Response(200, content=b"null"),
    "no keys field": httpx.Response(200, json={}),
    "keys not a list": httpx.Response(200, json={"keys": {"main": jwk("main")}}),
    "empty set": httpx.Response(200, json={"keys": []}),
    "no usable key": httpx.Response(200, json={"keys": [jwk("main", use="enc")]}),
}


@pytest.mark.parametrize("failure", BAD_RESPONSES.values(), ids=BAD_RESPONSES.keys())
def test_bad_response_is_a_failed_fetch(client, server, clock, failure):
    server.failure = failure
    with pytest.raises(KeysUnavailableError):
        client.get_key("main")
    # o singura cerere: redirect-ul nu este urmat
    assert server.fetches == 1

    server.failure = None
    clock.advance(RETRY_SECONDS)
    client.get_key("main")

    # acelasi raspuns nu sterge cheile deja descarcate
    server.failure = failure
    clock.advance(FRESH_SECONDS)
    assert modulus(client.get_key("main")) == expected_modulus("main")
    assert server.fetches == 3


UNUSABLE_KEYS = {
    "wrong type": jwk("bad", kty="EC"),
    "symmetric": {"kty": "oct", "kid": "bad", "k": "c2VjcmV0"},
    "private key": private_jwk("bad"),
    "under 2048 bits": jwk("bad", key="short"),
    "encryption key": jwk("bad", use="enc"),
    "other algorithm": jwk("bad", alg="RS512"),
    "no modulus": jwk("bad", n=MISSING),
    "invalid modulus": jwk("bad", n="***"),
    "numeric modulus": jwk("bad", n=5),
    "empty kid": {**jwk("bad"), "kid": ""},
    "numeric kid": {**jwk("bad"), "kid": 7},
    "list kid": {**jwk("bad"), "kid": ["bad"]},
    "not an object": "bad",
    "null": None,
}
UNUSABLE_KEYS["no kid"] = {k: v for k, v in jwk("bad").items() if k != "kid"}


@pytest.mark.parametrize("bad_key", UNUSABLE_KEYS.values(), ids=UNUSABLE_KEYS.keys())
def test_one_bad_key_does_not_spoil_the_others(server, client, bad_key):
    server.keys = [bad_key, jwk("main")]
    assert modulus(client.get_key("main")) == expected_modulus("main")
    for kid in ("bad", ""):
        with pytest.raises(TokenRejectedError):
            client.get_key(kid)


@pytest.mark.parametrize("missing", ["alg", "use"])
def test_key_without_alg_or_use_is_accepted(server, client, missing):
    # Microsoft Entra nu publica alg
    server.keys = [jwk("main", **{missing: MISSING})]
    assert modulus(client.get_key("main")) == expected_modulus("main")


def test_failure_is_logged_without_the_response_body(client, server, caplog):
    server.failure = httpx.Response(500, text="body-that-must-stay-private")
    with caplog.at_level(logging.DEBUG, logger="app"), pytest.raises(KeysUnavailableError):
        client.get_key("main")
    assert [r.levelname for r in caplog.records if r.name.startswith("app.")] == ["WARNING"]
    assert "body-that-must-stay-private" not in caplog.text


# fire de executie

class BlockedRequest:
    # tine cererea JWKS deschisa pana cand testul o elibereaza
    def __init__(self, server):
        self.entered = threading.Event()
        self.release = threading.Event()
        server.on_request = self.wait

    def wait(self):
        self.entered.set()
        assert self.release.wait(WAIT)


def lookup(client, kid="main"):
    try:
        return modulus(client.get_key(kid))
    except KeysUnavailableError:
        return "unavailable"


def concurrent_lookups(client, server) -> list:
    # cate cereri pot astepta, toate pornite cat timp descarcarea este blocata
    blocked = BlockedRequest(server)
    barrier = threading.Barrier(MAX_WAITING_REQUESTS)

    def request():
        barrier.wait(WAIT)
        return lookup(client)

    with ThreadPoolExecutor(MAX_WAITING_REQUESTS) as pool:
        futures = [pool.submit(request) for _ in range(MAX_WAITING_REQUESTS)]
        try:
            assert blocked.entered.wait(WAIT)
        finally:
            blocked.release.set()
        return [future.result(WAIT) for future in futures]


@pytest.mark.parametrize("failure", [None, OUTAGE], ids=["success", "outage"])
def test_concurrent_requests_cause_one_fetch(client, server, failure):
    server.failure = failure
    expected = "unavailable" if failure else expected_modulus("main")
    assert concurrent_lookups(client, server) == [expected] * MAX_WAITING_REQUESTS
    assert server.fetches == 1


@pytest.mark.parametrize("cold", [True, False], ids=["no keys yet", "unknown kid"])
def test_only_a_few_requests_wait_for_a_download(client, server, clock, cold):
    # altfel cateva token-uri cu kid inventat ar ocupa toate firele serverului
    if not cold:
        client.get_key("main")
        clock.advance(MIN_REFRESH_SECONDS)
    server.keys = [jwk("main"), jwk("next")]
    before = server.fetches
    blocked = BlockedRequest(server)

    with ThreadPoolExecutor(MAX_WAITING_REQUESTS + 2) as pool:
        try:
            futures = [pool.submit(lookup, client, "next") for _ in range(MAX_WAITING_REQUESTS + 1)]
            # descarcarea este blocata, deci singura cerere care se poate termina este cea refuzata
            done, waiting = wait(futures, timeout=WAIT, return_when=FIRST_COMPLETED)
            assert [future.result() for future in done] == ["unavailable"]
            if not cold:
                # o cheie cunoscuta nu asteapta si nu este limitata
                assert pool.submit(lookup, client, "main").result(WAIT / 2) == expected_modulus("main")
            assert not any(future.done() for future in waiting)
        finally:
            blocked.release.set()
        assert [future.result(WAIT) for future in waiting] == [expected_modulus("next")] * MAX_WAITING_REQUESTS

    assert server.fetches == before + 1


def test_waiting_places_are_released_after_failure_and_success(client, server, clock):
    for failure in (OUTAGE, OUTAGE, None, None):
        server.failure = failure
        expected = "unavailable" if failure else expected_modulus("main")
        # daca un loc ar ramane ocupat, o cerere din rundele reusite ar fi refuzata
        assert concurrent_lookups(client, server) == [expected] * MAX_WAITING_REQUESTS
        clock.advance(MAX_STALE_SECONDS)
    assert server.fetches == 4


def test_thread_with_a_stale_key_does_not_wait_for_the_refresh(client, server, clock):
    client.get_key("main")
    clock.advance(FRESH_SECONDS)
    blocked = BlockedRequest(server)

    with ThreadPoolExecutor(2) as pool:
        try:
            refreshing = pool.submit(client.get_key, "main")
            assert blocked.entered.wait(WAIT)
            # cererea de mai sus este inca blocata cand primim cheia veche
            assert modulus(pool.submit(client.get_key, "main").result(WAIT / 2)) == expected_modulus("main")
            assert not refreshing.done()
        finally:
            blocked.release.set()
        refreshing.result(WAIT)

    assert server.fetches == 2
