# cheia RSA locala cu care furnizorul de dezvoltare semneaza token-urile
# ramane pe disc intre reporniri, ca token-urile deja emise sa fie valabile in continuare

import base64
import hashlib
import json
import os
import secrets
import stat
from dataclasses import dataclass
from pathlib import Path

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

KEY_SIZE = 2048


class SigningKeyError(Exception):
    """Cheia nu poate fi folosita; mesajul nu contine niciodata continutul ei."""


@dataclass(frozen=True)
class SigningKey:
    private_key: rsa.RSAPrivateKey
    kid: str
    public_jwk: dict[str, str]


def load_or_create_signing_key(path: Path) -> SigningKey:
    try:
        if not path.exists():
            _create(path)
        _check_permissions(path)
        content = path.read_bytes()
    except OSError as error:
        raise SigningKeyError(f"{path} cannot be read or created ({type(error).__name__})") from error

    # un fisier invalid nu se suprascrie: poate fi pus acolo intentionat, iar o cheie
    # noua ar invalida fara avertisment toate token-urile emise
    try:
        private_key = serialization.load_pem_private_key(content, password=None)
    except (ValueError, TypeError, UnsupportedAlgorithm):
        raise SigningKeyError(f"{path} is not a valid private key; "
                              "delete it and restart to generate a new one") from None
    if not isinstance(private_key, rsa.RSAPrivateKey) or private_key.key_size < KEY_SIZE:
        raise SigningKeyError(f"{path} is not an RSA key of at least {KEY_SIZE} bits; "
                              "delete it and restart to generate a new one")
    return _to_signing_key(private_key)


def _create(path: Path) -> None:
    # 0700 restrictioneaza folderul si pe Windows (Python 3.13 il traduce in ACL-uri,
    # mostenite de fisier); la un folder deja existent permisiunile nu se schimba
    path.parent.mkdir(mode=0o700, exist_ok=True)
    content = rsa.generate_private_key(public_exponent=65537, key_size=KEY_SIZE).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    # cheia apare la calea finala abia dupa ce e scrisa complet, ca un alt proces sa nu
    # citeasca jumatate din ea si ca o oprire brusca sa nu lase un fisier invalid
    temporary = path.with_name(f"{path.name}.{secrets.token_hex(8)}.tmp")
    try:
        with open(temporary, "xb", opener=lambda name, flags: os.open(name, flags, 0o600)) as file:
            file.write(content)
        # os.link nu suprascrie: daca alt proces a creat intre timp cheia, o folosim pe a lui
        os.link(temporary, path)
    except FileExistsError:
        pass
    finally:
        temporary.unlink(missing_ok=True)


def _check_permissions(path: Path) -> None:
    # pe Windows bitii de mod nu descriu ACL-urile, deci verificarea nu ar spune nimic
    if os.name == "posix" and stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise SigningKeyError(f"{path} is accessible to other users; run: chmod 600 {path}")


def _to_signing_key(private_key: rsa.RSAPrivateKey) -> SigningKey:
    public = RSAAlgorithm.to_jwk(private_key.public_key(), as_dict=True)
    # amprenta RFC 7638: exact aceste campuri, in ordine alfabetica, fara spatii
    thumbprint_input = json.dumps({"e": public["e"], "kty": "RSA", "n": public["n"]},
                                  separators=(",", ":"))
    digest = hashlib.sha256(thumbprint_input.encode("ascii")).digest()
    kid = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    # campurile publice sunt alese explicit, ca nimic privat sa nu poata fi publicat
    return SigningKey(private_key=private_key, kid=kid,
                      public_jwk={"kty": "RSA", "use": "sig", "alg": "RS256", "kid": kid,
                                  "n": public["n"], "e": public["e"]})
