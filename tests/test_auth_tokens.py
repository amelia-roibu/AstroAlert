# validarea token-urilor: ce se accepta, ce se respinge si ca nicio intrare nu produce
# alta exceptie decat TokenRejectedError

import json
import logging
import time

import httpx
import pytest

from app.auth.errors import KeysUnavailableError, TokenRejectedError
from app.auth.tokens import LEEWAY_SECONDS, TokenClaims
from auth_helpers import (AUDIENCE, ISSUER, MISSING, OID, FakeJwks, b64url, jwk, make_claims, make_token,
                          public_pem, raw_token)


@pytest.fixture
def server():
    return FakeJwks(jwk("main"))


@pytest.fixture
def validator(server):
    return server.validator()


def seconds_from_now(seconds: int) -> int:
    return int(time.time()) + seconds


def assert_rejected(validator, token):
    with pytest.raises(TokenRejectedError):
        validator.validate(token)


# token-uri acceptate

def test_valid_token(validator):
    claims = validator.validate(make_token(roles=["User", "Admin"]))
    assert claims == TokenClaims(entra_object_id=OID, email="ana@example.com",
                                 roles=frozenset({"User", "Admin"}))


def test_audience_may_be_a_list(validator):
    validator.validate(make_token(aud=["api://other", AUDIENCE]))


def test_missing_nbf_is_accepted(validator):
    validator.validate(make_token(nbf=MISSING))


def test_clock_difference_inside_the_leeway_is_accepted(validator):
    assert LEEWAY_SECONDS == 60
    validator.validate(make_token(exp=seconds_from_now(-30)))
    validator.validate(make_token(nbf=seconds_from_now(30)))


# claim-uri standard

@pytest.mark.parametrize("claims", [
    {"exp": MISSING}, {"iss": MISSING}, {"aud": MISSING}, {"oid": MISSING},
    {"exp": None}, {"iss": None}, {"aud": None}, {"oid": None},
    {"aud": "api://other"}, {"aud": AUDIENCE + "/"}, {"aud": []}, {"aud": [5]}, {"aud": {"a": 1}},
    {"iss": "https://evil.example.test"}, {"iss": ISSUER + "/"}, {"iss": [ISSUER]}, {"iss": 5},
    {"exp": "soon"}, {"exp": []}, {"exp": float("inf")}, {"exp": float("nan")},
    {"nbf": "soon"}, {"nbf": []}, {"nbf": float("inf")}, {"iat": []}, {"iat": float("inf")},
], ids=lambda claims: json.dumps({k: "MISSING" if v is MISSING else v for k, v in claims.items()}))
def test_missing_or_wrong_standard_claims_are_rejected(validator, claims):
    assert_rejected(validator, make_token(**claims))


@pytest.mark.parametrize("claim, seconds", [("exp", -120), ("nbf", 120)])
def test_time_beyond_the_leeway_is_rejected(validator, claim, seconds):
    assert_rejected(validator, make_token(**{claim: seconds_from_now(seconds)}))


# semnatura si antet

def test_token_signed_with_another_key_is_rejected(validator):
    assert_rejected(validator, make_token(key="attacker", header={"kid": "main"}))


def test_changed_payload_is_rejected(validator):
    header, _, signature = make_token().split(".")
    payload = b64url(json.dumps(make_claims(roles=["Admin"])).encode())
    assert_rejected(validator, f"{header}.{payload}.{signature}")


def test_missing_signature_is_rejected(validator):
    header, payload, _ = make_token().split(".")
    assert_rejected(validator, f"{header}.{payload}.")


@pytest.mark.parametrize("alg", ["none", "HS256", "RS384", "RS512", "PS256"])
def test_other_algorithms_are_rejected_before_any_key_lookup(validator, server, alg):
    # HS256 este semnat cu cheia publica; un validator care crede antetul l-ar accepta
    assert_rejected(validator, make_token(alg=alg))
    assert server.fetches == 0


@pytest.mark.parametrize("header", [
    {"alg": MISSING}, {"alg": None}, {"alg": "rs256"}, {"alg": "None"}, {"alg": ["RS256"]}, {"alg": 256},
    {"kid": MISSING}, {"kid": None}, {"kid": ""}, {"kid": 7}, {"kid": ["main"]}, {"kid": {"a": 1}},
], ids=lambda header: json.dumps({k: "MISSING" if v is MISSING else v for k, v in header.items()}))
def test_invalid_header_is_rejected_before_any_key_lookup(validator, server, header):
    assert_rejected(validator, make_token(header=header))
    assert server.fetches == 0


def test_unknown_kid_is_rejected(validator):
    assert_rejected(validator, make_token(header={"kid": "unknown"}))


ATTACKER_KEY_HEADERS = [{"jku": "https://evil.example.test/keys"}, {"x5u": "https://evil.example.test/cert"},
                        {"jwk": jwk("attacker")}]


@pytest.mark.parametrize("extra", ATTACKER_KEY_HEADERS, ids=lambda header: next(iter(header)))
def test_keys_offered_by_the_token_are_never_used(validator, server, extra):
    # semnat de atacator, cu propria cheie sugerata in antet
    assert_rejected(validator, make_token(key="attacker", header={"kid": "main", **extra}))
    # un token corect ramane valid, iar adresa din antet nu este contactata
    validator.validate(make_token(header=extra))
    assert {request.url.host for request in server.requests} == {"identity.example.test"}


# intrari care nu sunt token-uri

GOOD_HEADER = b'{"alg":"RS256","kid":"main"}'
# destul de adanc incat parserul JSON sa ridice RecursionError
NESTED = b"[" * 50_000 + b"]" * 50_000

JUNK = {
    "empty": "",
    "space": " ",
    "word": "abc",
    "dots": "..",
    "many dots": "a.b.c.d.e",
    "non-ascii": "\u0219.\u00e9.\u4f60",
    "surrogate": "\ud800.\ud800.\ud800",
    "nul": "\x00.\x00.\x00",
    "bad base64": "!!!.???.***",
    "header not json": raw_token(b"not json", b"{}"),
    "header not utf-8": raw_token(b"\xff\xfe", b"{}"),
    "header list": raw_token(b"[]", b"{}"),
    "header null": raw_token(b"null", b"{}"),
    "header nested": raw_token(NESTED, b"{}"),
    "header kid surrogate": raw_token(b'{"alg":"RS256","kid":"\\ud800"}', b"{}"),
    "payload not json": raw_token(GOOD_HEADER, b"not json"),
    "payload not utf-8": raw_token(GOOD_HEADER, b"\xff\xfe"),
    "payload list": raw_token(GOOD_HEADER, b"[]"),
    "payload nested": raw_token(GOOD_HEADER, NESTED),
    "public key": public_pem().decode(),
}


@pytest.mark.parametrize("token", JUNK.values(), ids=JUNK.keys())
def test_junk_is_rejected_without_another_exception(validator, token):
    assert_rejected(validator, token)


# oid

def test_uppercase_oid_is_returned_lowercase(validator):
    assert validator.validate(make_token(oid=OID.upper())).entra_object_id == OID


@pytest.mark.parametrize("oid", [
    "", "ana", 5, [OID], OID.replace("-", ""), f"{{{OID}}}", f"urn:uuid:{OID}", f" {OID}", f"{OID}\n",
    OID[:-1], OID + "0", "g" + OID[1:], "\uff13" + OID[1:], OID.replace("-", "", 1) + "-",
], ids=ascii)
def test_non_canonical_oid_is_rejected(validator, oid):
    assert_rejected(validator, make_token(oid=oid))


# roluri

@pytest.mark.parametrize("roles, expected", [
    (MISSING, set()), ([], set()), (["Admin"], {"Admin"}), (["User", "User"], {"User"}),
], ids=["missing", "empty", "admin", "repeated"])
def test_accepted_roles(validator, roles, expected):
    assert validator.validate(make_token(roles=roles)).roles == frozenset(expected)


@pytest.mark.parametrize("roles", [None, "Admin", "", 5, True, {"Admin": True}, ["Admin", 5], ["Admin", None],
                                   [["Admin"]]], ids=json.dumps)
def test_malformed_roles_are_rejected(validator, roles):
    assert_rejected(validator, make_token(roles=roles))


# tipul token-ului si email

def test_application_token_is_rejected(validator):
    assert_rejected(validator, make_token(idtyp="app"))
    validator.validate(make_token(idtyp="user"))


@pytest.mark.parametrize("email, expected", [
    (" ana@example.com ", "ana@example.com"), ("a" * 320, "a" * 320), ("a" * 321, None),
    (MISSING, None), (None, None), ("", None), ("   ", None), (5, None), (["ana@example.com"], None),
    ("ana@example.com\nBcc: x@example.com", None), ("ana\ud800@example.com", None),
], ids=["spaces", "320", "321", "missing", "null", "empty", "blank", "number", "list", "newline", "surrogate"])
def test_email_is_optional_contact_data(validator, email, expected):
    assert validator.validate(make_token(email=email)).email == expected


# chei indisponibile si mesaje

def test_unavailable_keys_are_not_reported_as_a_bad_token(validator, server):
    server.failure = httpx.ConnectError("connection refused")
    with pytest.raises(KeysUnavailableError):
        validator.validate(make_token())


@pytest.mark.parametrize("overrides", [
    {"iss": "secret-value"}, {"aud": "secret-value"}, {"oid": "secret-value"}, {"roles": "secret-value"},
    {"exp": "secret-value"}, {"header": {"kid": "secret-value"}}, {"header": {"alg": "secret-value"}},
], ids=json.dumps)
def test_rejection_reason_and_logs_do_not_contain_token_values(validator, caplog, overrides):
    token = make_token(**overrides)
    with caplog.at_level(logging.DEBUG, logger="app"), pytest.raises(TokenRejectedError) as error:
        validator.validate(token)
    text = str(error.value) + caplog.text
    assert str(error.value)
    assert "secret-value" not in text
    assert not any(segment in text for segment in token.split("."))
