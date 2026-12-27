# scrierea emailurilor ca fisiere .eml si alegerea sender-ului din configurare
import logging
import os
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from email import message_from_bytes, policy
from email.utils import parsedate_to_datetime
from pathlib import Path

import pytest

from app.core import config
from app.mail import sender as sender_module
from app.mail.sender import (EmailConfigurationError, EmailSendError, InvalidEmailError, LocalFileSender,
                             OutgoingEmail, create_email_sender)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TO, FROM = "ana@example.com", "alerts@astroalert.example"
LINK = "https://astroalert.example/placeholder?value=" + "aB3-_." * 200 + "END"
TEXT = f"Prima linie: ăîșțâ → 1,000 km\n\n.\nFrom here\nUnsubscribe: {LINK}\n"
LINE_BREAKS = ["\r", "\n", "\r\n", "\x0b", "\x0c", "\x1c", "\x85", "\u2028", "\u2029", "\x00"]


@pytest.fixture
def folder(tmp_path):
    return tmp_path / "a" / "emails"


@pytest.fixture
def local(folder):
    return LocalFileSender(folder, FROM)


def message(**values) -> OutgoingEmail:
    return OutgoingEmail(**{"recipient": TO, "subject": "Reminder: eclipsă", "text": TEXT, **values})


def read(path: Path):
    return message_from_bytes(path.read_bytes(), policy=policy.default)


# --- fisierul ---

def test_written_file_is_a_standard_plain_text_email(local, folder):
    before = datetime.now(UTC) - timedelta(seconds=1)
    local.send(message())
    [path] = folder.iterdir()
    email = read(path)
    assert not email.defects and all(not value.defects for value in email.values())
    assert email["To"] == TO
    assert email["From"].addresses[0].addr_spec == FROM
    assert email["From"].addresses[0].display_name == "AstroAlert"
    assert email["Subject"] == "Reminder: eclipsă"
    assert before <= parsedate_to_datetime(email["Date"]) <= datetime.now(UTC)
    # fara numele calculatorului
    assert re.fullmatch(r"<[^@\s]+@astroalert\.example>", email["Message-ID"])
    assert (email.get_content_type(), email.get_content_charset()) == ("text/plain", "utf-8")
    assert not email.is_multipart()
    # diacriticele si linkul lung raman neschimbate
    assert email.get_content().replace("\r\n", "\n") == TEXT
    assert set(email.keys()) == {"From", "To", "Subject", "Date", "Message-ID", "MIME-Version", "Content-Type",
                                 "Content-Transfer-Encoding"}


def test_file_name_has_the_utc_time_and_no_address(local, folder):
    local.send(message())
    local.send(message())
    names = [path.name for path in folder.iterdir()]
    assert len(names) == 2
    for name in names:
        moment = re.fullmatch(r"(\d{8}T\d{12})Z-[0-9a-f]{32}\.eml", name)[1]
        assert abs(datetime.strptime(moment, "%Y%m%dT%H%M%S%f").replace(tzinfo=UTC)
                   - datetime.now(UTC)) < timedelta(minutes=1)


def test_long_subject_and_address_are_unchanged(local, folder):
    recipient, subject = "a" * 64 + "@" + "sub." * 40 + "example.com", "Reminder: ș " * 40 + "end"
    local.send(message(recipient=recipient, subject=subject))
    [path] = folder.iterdir()
    assert read(path)["To"].addresses[0].addr_spec == recipient
    assert read(path)["Subject"] == subject


def test_simultaneous_sends_write_separate_complete_files(folder):
    senders = [LocalFileSender(folder, FROM) for _ in range(4)]
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda number: senders[number % 4].send(message(subject=f"Email {number}")), range(40)))
    paths = list(folder.iterdir())
    assert len(paths) == 40 and all(path.suffix == ".eml" for path in paths)
    emails = [read(path) for path in paths]
    assert {email["Subject"] for email in emails} == {f"Email {number}" for number in range(40)}
    assert all(email.get_content().replace("\r\n", "\n") == TEXT for email in emails)


# --- erori si revenire ---

@pytest.mark.parametrize("step", ["fsync", "replace"])
def test_interrupted_write_leaves_no_file_and_the_next_send_works(local, folder, monkeypatch, step):
    def fail(*args):
        # in acest moment nu exista nimic la calea finala
        assert [path.suffix for path in folder.iterdir()] == [".tmp"]
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(sender_module.os, step, fail)
        with pytest.raises(EmailSendError, match="OSError"):
            local.send(message())
    assert list(folder.iterdir()) == []
    local.send(message())
    assert [path.suffix for path in folder.iterdir()] == [".eml"]


def test_ctrl_c_during_the_write_leaves_no_file(local, folder, monkeypatch):
    def interrupt(*args):
        raise KeyboardInterrupt

    monkeypatch.setattr(sender_module.os, "replace", interrupt)
    with pytest.raises(KeyboardInterrupt):
        local.send(message())
    assert list(folder.iterdir()) == []


def test_original_error_is_kept_when_the_temporary_file_cannot_be_deleted(local, monkeypatch):
    def fail(error):
        def raise_error(*args, **kwargs):
            raise error
        return raise_error

    monkeypatch.setattr(sender_module.os, "replace", fail(OSError("disk full")))
    monkeypatch.setattr(sender_module.Path, "unlink", fail(PermissionError("in use")))
    with pytest.raises(EmailSendError, match=r"\(OSError\)"):
        local.send(message())


def test_temporary_file_is_in_the_same_folder_and_complete_before_the_rename(local, folder, monkeypatch):
    replaced = []
    real_replace = os.replace

    def spy(source, target):
        replaced.append((Path(source), Path(target), read(Path(source))["Subject"]))
        real_replace(source, target)

    monkeypatch.setattr(sender_module.os, "replace", spy)
    local.send(message())
    [(source, target, subject)] = replaced
    assert source.parent == target.parent == folder
    assert target.suffix == ".eml" and source.suffix == ".tmp" and subject == "Reminder: eclipsă"


def test_folder_that_cannot_be_used_is_a_send_error(tmp_path):
    occupied = tmp_path / "file"
    occupied.write_text("keep")
    for target in (occupied, occupied / "emails"):
        with pytest.raises(EmailSendError):
            LocalFileSender(target, FROM).send(message())
    assert occupied.read_text() == "keep"


def test_impossible_folder_path_is_a_send_error():
    with pytest.raises(EmailSendError):
        LocalFileSender(Path("bad\0path"), FROM).send(message())


def test_folder_without_write_permission_is_a_send_error(local, folder, monkeypatch):
    folder.mkdir(parents=True)

    def denied(*args, **kwargs):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(sender_module, "open", denied, raising=False)
    with pytest.raises(EmailSendError, match="PermissionError"):
        local.send(message())
    assert list(folder.iterdir()) == []


def test_text_that_cannot_be_encoded_is_a_send_error(local, folder):
    with pytest.raises(InvalidEmailError):
        local.send(message(text="broken \ud800 secret-text"))
    assert not folder.exists() or list(folder.iterdir()) == []


# --- antete ---

@pytest.mark.parametrize("line_break", LINE_BREAKS, ids=ascii)
@pytest.mark.parametrize("position", ["{0}ana@example.com", "ana@example.com{0}", "ana@example.com{0}Bcc: x@example.com"])
def test_line_breaks_in_headers_are_refused(folder, line_break, position):
    value = position.format(line_break)
    for create in (lambda: message(recipient=value), lambda: message(subject=value),
                   lambda: LocalFileSender(folder, value)):
        with pytest.raises(InvalidEmailError) as error:
            create()
        assert "example.com" not in str(error.value)


@pytest.mark.parametrize("value", [None, "", "   ", "ana", "ana@", "@example.com", "ana@example.com, ben@example.com",
                                   "Ana <ana@example.com>", "ana@example.com ben@example.com", "ana @example.com",
                                   "ană@example.com", "ana@exämple.com", "<ana@example.com>",
                                   "ana(comment)@example.com"])
def test_only_one_plain_address_is_accepted(folder, value):
    for create in (lambda: message(recipient=value), lambda: LocalFileSender(folder, value)):
        with pytest.raises(InvalidEmailError) as error:
            create()
        assert not (value or "").strip() or value not in str(error.value)


@pytest.mark.parametrize("subject", [None, "", "  "])
def test_empty_subject_is_refused(subject):
    with pytest.raises(InvalidEmailError):
        message(subject=subject)


def test_encoded_line_break_in_the_subject_is_refused():
    # biblioteca ar decoda secventa la citire: "a\r\nBcc: x@y.z"
    with pytest.raises(InvalidEmailError):
        message(subject="=?utf-8?q?a=0d=0aBcc:_x=40y.z?= x")


@pytest.mark.parametrize("text", [None, 5, b"bytes"])
def test_text_must_be_a_string(text):
    with pytest.raises(InvalidEmailError):
        message(text=text)


# --- date personale ---

def test_nothing_personal_is_logged_or_shown(local, folder, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    secrets = (TO, "ana", LINK, "aB3-_.", "eclipsă", "Prima linie")
    email = message()
    local.send(email)
    errors = []
    with monkeypatch.context() as patch:
        patch.setattr(sender_module.os, "replace", lambda *args: (_ for _ in ()).throw(OSError("disk full")))
        with pytest.raises(EmailSendError) as error:
            local.send(email)
        errors.append(error)
    with pytest.raises(EmailSendError) as error:
        local.send(message(text=f"{TEXT}\ud800"))
    errors.append(error)
    for error in errors:
        logging.getLogger("test").error("failed", exc_info=error.value)
    names = " ".join(path.name for path in folder.iterdir())
    # fara propriile linii de cod din traceback
    log = "\n".join(record.getMessage() for record in caplog.records)
    chain = "\n".join(str(item) + repr(item) for error in errors
                      for item in (error.value, error.value.__cause__) if item)
    assert "Email written to" in log and "encoded" in chain
    for secret in secrets:
        assert secret not in log + chain + names + repr(email), secret


def test_encoding_error_does_not_show_its_cause(local):
    # eroarea originala are textul complet in atributul "object"
    with pytest.raises(InvalidEmailError) as error:
        local.send(message(text="\ud800"))
    assert error.value.__cause__ is None and error.value.__suppress_context__


# --- configurarea ---

def test_default_sender_writes_to_the_configured_folder(tmp_path, monkeypatch):
    # conftest.py muta folderul implicit in afara proiectului
    assert config.EMAIL_SENDER == "local"
    assert PROJECT_ROOT not in config.EMAIL_OUTPUT_DIR.parents
    monkeypatch.setattr(config, "EMAIL_OUTPUT_DIR", tmp_path / "out")
    monkeypatch.setattr(config, "EMAIL_FROM", "me@example.org")
    create_email_sender().send(message())
    [path] = (tmp_path / "out").iterdir()
    assert read(path)["From"].addresses[0].addr_spec == "me@example.org"


@pytest.mark.parametrize("value", ["azure", "LOCAL", "local "])
def test_unknown_sender_is_a_clear_error(monkeypatch, value):
    monkeypatch.setattr(config, "EMAIL_SENDER", value)
    with pytest.raises(EmailConfigurationError, match="EMAIL_SENDER.*supported values: local"):
        create_email_sender()


@pytest.mark.parametrize("value", ["not an address", "AstroAlert <alerts@example.com>", "a@example.com\r\nBcc: x@y.z"])
def test_invalid_from_address_is_a_configuration_error(monkeypatch, value):
    monkeypatch.setattr(config, "EMAIL_FROM", value)
    with pytest.raises(EmailConfigurationError, match="EMAIL_FROM"):
        create_email_sender()


PRINT_CONFIG = ("import app.core.config as c; print(c.EMAIL_SENDER, c.EMAIL_FROM, "
                "c.EMAIL_OUTPUT_DIR.relative_to(c.PROJECT_ROOT).as_posix())")


def run_python(root: Path, code: str, **variables: str) -> str:
    env = {name: value for name, value in os.environ.items() if not name.startswith("EMAIL_") and name != "PYTHONPATH"}
    result = subprocess.run([sys.executable, "-c", code], cwd=root, env={**env, **variables},
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


@pytest.fixture
def project_copy(tmp_path):
    root = tmp_path / "project"
    shutil.copytree(PROJECT_ROOT / "app", root / "app", ignore=shutil.ignore_patterns("__pycache__"))
    return root


def test_settings_come_from_the_env_file(project_copy):
    assert run_python(project_copy, PRINT_CONFIG) == "local alerts@astroalert.example .emails"
    (project_copy / ".env").write_text("EMAIL_SENDER=azure\nEMAIL_FROM=a@example.org\nEMAIL_OUTPUT_DIR=out/mail\n")
    assert run_python(project_copy, PRINT_CONFIG) == "azure a@example.org out/mail"
    assert run_python(project_copy, PRINT_CONFIG, EMAIL_OUTPUT_DIR="") == "azure a@example.org .emails"


def test_api_starts_with_an_unknown_sender(project_copy):
    code = ("from fastapi.testclient import TestClient; from app.main import app; "
            "print(TestClient(app).get('/health').status_code); from app.mail import sender\n"
            "try: sender.create_email_sender()\n"
            "except sender.EmailConfigurationError as error: print(error)")
    output = run_python(project_copy, code, EMAIL_SENDER="azure", EMAIL_FROM="broken")
    assert output.splitlines() == ["200", "Unknown EMAIL_SENDER 'azure'; supported values: local"]
    assert not (project_copy / ".emails").exists()


@pytest.mark.parametrize("path", [".emails/20261205T000000000000Z-1.eml", ".emails/.x.eml.tmp", "elsewhere/x.eml"])
def test_written_emails_are_ignored_by_git(tmp_path, path):
    # intr-un repository nou, ca regulile globale sau locale sa nu conteze
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    shutil.copy(PROJECT_ROOT / ".gitignore", tmp_path / ".gitignore")
    result = subprocess.run(["git", "-C", str(tmp_path), "-c", "core.excludesFile=", "check-ignore", "-q", path])
    assert result.returncode == 0


def test_check_accepts_a_new_folder_and_leaves_nothing_in_it(tmp_path):
    folder = tmp_path / "new" / "emails"

    LocalFileSender(folder, "alerts@astroalert.example").check()

    assert folder.is_dir() and list(folder.iterdir()) == []


@pytest.mark.parametrize("path", ["file", "file/emails", "nul\0character"])
def test_check_refuses_a_folder_that_cannot_be_used(tmp_path, path):
    (tmp_path / "file").touch()

    with pytest.raises(EmailConfigurationError, match="EMAIL_OUTPUT_DIR"):
        LocalFileSender(tmp_path / path, "alerts@astroalert.example").check()


def test_check_uses_a_path_as_long_as_the_real_one(tmp_path, monkeypatch):
    # altfel, intr-un folder cu o cale foarte lunga, proba ar reusi, iar fiecare email ar esua
    probes, written = [], []
    real_touch, real_replace = Path.touch, os.replace

    def touch(path, *args, **kwargs):
        probes.append(path.name)
        real_touch(path, *args, **kwargs)

    def replace(source, target):
        written.append(Path(source).name)
        real_replace(source, target)

    monkeypatch.setattr(Path, "touch", touch)
    monkeypatch.setattr(sender_module.os, "replace", replace)
    sender = LocalFileSender(tmp_path, "alerts@astroalert.example")
    sender.check()
    sender.send(OutgoingEmail("ana@example.com", "Subject", "Text"))

    assert len(probes) == len(written) == 1
    assert len(probes[0]) == len(written[0])
