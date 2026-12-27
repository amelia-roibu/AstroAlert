# trimiterea emailurilor, in spatele unei interfete mici
# local, fiecare email devine un fisier .eml; Azure Communication Services va fi alta implementare (#50)

import logging
import os
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.headerregistry import Address
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import format_datetime, make_msgid
from pathlib import Path
from typing import Protocol
from uuid import uuid4

from app.core import config

logger = logging.getLogger(__name__)


class EmailSendError(Exception):
    """The email was not sent. The message never contains the address, the link or the content."""


class InvalidEmailError(EmailSendError):
    """An address, the subject, the text or the unsubscribe link cannot be used."""


class EmailConfigurationError(Exception):
    """The email settings are not valid, so no email can be sent."""


def _require_one_line(value: str, name: str) -> None:
    # isprintable refuza CR, LF si celelalte separatoare de linie (de ex. U+0085, U+2028):
    # un rand nou intr-un antet ar permite adaugarea altor antete
    if not isinstance(value, str) or not value.strip() or not value.isprintable():
        raise InvalidEmailError(f"The {name} must be a single line of visible text")


def _address(value: str, name: str, display_name: str = "") -> Address:
    # exact o adresa, fara nume si fara lista; mesajul erorii nu contine valoarea
    _require_one_line(value, name)
    try:
        address = Address(display_name=display_name, addr_spec=value)
    except Exception:
        # pentru unele valori gresite, biblioteca standard ridica si IndexError
        address = None
    # biblioteca accepta si forme pe care le rescrie, de ex. "ana @example.com"
    if address is None or not address.domain or address.addr_spec != value or not value.isascii():
        raise InvalidEmailError(f"The {name} is not a valid email address") from None
    return address


@dataclass(frozen=True)
class OutgoingEmail:
    # continutul nu apare in repr, deci nici in loguri; un antet invalid este refuzat
    # la creare, pentru orice implementare
    recipient: str = field(repr=False)
    subject: str = field(repr=False)
    text: str = field(repr=False)

    def __post_init__(self) -> None:
        _address(self.recipient, "recipient")
        _require_one_line(self.subject, "subject")
        if "=?" in self.subject:
            # un "encoded word" ar fi decodat la citire si poate ascunde un rand nou
            raise InvalidEmailError("The subject must not contain encoded text")
        if not isinstance(self.text, str):
            raise InvalidEmailError("The text must be a string")


class EmailSender(Protocol):
    def check(self) -> None:
        """Raise EmailConfigurationError if no email can be sent at all."""

    def send(self, message: OutgoingEmail) -> None:
        """Send one email or raise EmailSendError."""


class LocalFileSender:
    # scrie fiecare email ca fisier .eml; nu trimite nimic in retea

    def __init__(self, directory: Path, sender_address: str) -> None:
        self._directory = directory
        self._from = _address(sender_address, "sender address", display_name="AstroAlert")

    def check(self) -> None:
        # o scriere de proba: un folder inutilizabil ar face sa esueze fiecare email
        # cu un nume de aceeasi lungime ca la trimitere, pentru limita lungimii caii
        probe = self._temporary(self._directory / self._file_name(datetime.now(UTC)))
        try:
            self._directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            probe.touch(exist_ok=False)
            probe.unlink()
        except (OSError, ValueError) as error:
            raise EmailConfigurationError(f"EMAIL_OUTPUT_DIR cannot be used ({type(error).__name__})") from error

    def send(self, message: OutgoingEmail) -> None:
        now = datetime.now(UTC)
        content = self._to_bytes(message, now)
        name = self._file_name(now)
        try:
            # 0700 si pe Windows (vezi app/dev_identity/keys.py); un folder existent nu se schimba
            self._directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            self._write(self._directory / name, content)
        except (OSError, ValueError) as error:
            # ValueError: o cale imposibila, de ex. cu caracterul NUL
            raise EmailSendError(f"The email file could not be written ({type(error).__name__})") from error
        logger.info("Email written to %s", name)

    def _to_bytes(self, message: OutgoingEmail, now: datetime) -> bytes:
        try:
            email = EmailMessage(policy=SMTP)
            email["From"] = self._from
            email["To"] = _address(message.recipient, "recipient")
            email["Subject"] = message.subject
            email["Date"] = format_datetime(now)
            # cu domeniul expeditorului: implicit ar contine numele calculatorului
            email["Message-ID"] = make_msgid(domain=self._from.domain)
            email.set_content(message.text)
            return email.as_bytes()
        except ValueError:
            # de ex. un caracter Unicode incomplet; eroarea originala contine textul emailului
            raise InvalidEmailError("The email could not be encoded") from None

    @staticmethod
    def _file_name(now: datetime) -> str:
        # fara adresa destinatarului
        return f"{now:%Y%m%dT%H%M%S%fZ}-{uuid4().hex}.eml"

    @staticmethod
    def _temporary(path: Path) -> Path:
        return path.with_name(f".{path.name}.tmp")

    @staticmethod
    def _write(path: Path, content: bytes) -> None:
        # fisierul apare la calea finala abia dupa ce este scris complet; cel temporar este
        # in acelasi folder, pentru ca os.replace este atomic doar in acelasi sistem de fisiere
        temporary = LocalFileSender._temporary(path)
        try:
            with open(temporary, "xb") as file:
                file.write(content)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, path)
        except BaseException:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                # eroarea initiala este cea utila; un .tmp ramas nu este niciodata citit ca email
                logger.warning("The temporary email file could not be deleted")
            raise


def create_email_sender() -> EmailSender:
    # configurarea este verificata aici, nu la import: o valoare gresita nu opreste API-ul
    if config.EMAIL_SENDER != "local":
        raise EmailConfigurationError(f"Unknown EMAIL_SENDER {config.EMAIL_SENDER!r}; supported values: local")
    try:
        return LocalFileSender(config.EMAIL_OUTPUT_DIR, config.EMAIL_FROM)
    except InvalidEmailError as error:
        raise EmailConfigurationError("EMAIL_FROM must be a plain email address") from error
