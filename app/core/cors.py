# accesul din browser al interfetei web, care ruleaza la alta adresa decat API-ul

import re
from ipaddress import AddressValueError, IPv6Address
from urllib.parse import urlsplit

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")
_HOST_RE = re.compile(r"[a-z0-9-]+(\.[a-z0-9-]+)*")


def _is_host(host: str) -> bool:
    if ":" not in host:
        return _HOST_RE.fullmatch(host) is not None
    try:
        return str(IPv6Address(host)) == host
    except AddressValueError:
        return False


def check_web_origin(value: str) -> str:
    # browserul trimite in antetul Origin exact schema://host[:port], cu litere mici si fara portul implicit;
    # o valoare scrisa altfel nu s-ar potrivi niciodata, deci este refuzata la pornire
    try:
        parts = urlsplit(value)
        host, port = parts.hostname, parts.port
    except ValueError:
        host = port = None
    name = f"[{host}]" if host and ":" in host else host
    default_port = {"http": 80, "https": 443}
    if (not host or not _is_host(host) or parts.scheme not in default_port or port in (0, default_port[parts.scheme])
            or value != f"{parts.scheme}://{name}" + (f":{port}" if port else "")):
        raise ValueError("WEB_ORIGIN must be a single address such as http://127.0.0.1:5173, "
                         "in lowercase, without a path, a trailing slash or a default port")
    if parts.scheme == "http" and host not in LOCAL_HOSTS:
        raise ValueError("WEB_ORIGIN must use https, except for localhost")
    return value


def enable_cors(app: FastAPI, web_origin: str | None) -> None:
    # fara WEB_ORIGIN niciun alt site nu poate citi raspunsurile din browser
    if web_origin is None:
        return
    # fara cookie-uri (allow_credentials): token-ul este trimis explicit, in antetul Authorization
    app.add_middleware(CORSMiddleware,
                       allow_origins=[check_web_origin(web_origin)],
                       allow_methods=["GET", "POST", "PATCH", "DELETE"],
                       allow_headers=["Authorization", "Content-Type"])
