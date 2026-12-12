import smtplib
import ssl
from typing import ClassVar

import pytest

import mailer
import settings
from mailer import MailError, send_login_code


class FakeSMTP:
    sent: ClassVar[list] = []
    fail_with: ClassVar[Exception | None] = None

    def __init__(self, host, port, timeout):
        self.address = (host, port)

    def __enter__(self):
        if FakeSMTP.fail_with:
            raise FakeSMTP.fail_with
        return self

    def __exit__(self, *exc):
        return False

    def starttls(self, context=None):
        FakeSMTP.tls_context = context

    def login(self, user, password):
        self.credentials = (user, password)

    def send_message(self, message, to_addrs=None):
        FakeSMTP.sent.append((self.address, getattr(self, "credentials", None), message, to_addrs))


@pytest.fixture(autouse=True)
def fake_smtp(monkeypatch):
    FakeSMTP.sent, FakeSMTP.fail_with = [], None
    monkeypatch.setattr(mailer.smtplib, "SMTP", FakeSMTP)
    for name in ("SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD", "SMTP_FROM"):
        monkeypatch.delenv(name, raising=False)


def test_outside_dev_mode_a_missing_mail_server_is_an_error_and_the_code_is_never_logged(monkeypatch, caplog):
    monkeypatch.setattr(settings, "DEV_MODE", False)
    with caplog.at_level("DEBUG", logger="mailer"), pytest.raises(MailError):
        send_login_code("user@example.com", "123456")
    assert "123456" not in caplog.text
    assert "user@example.com" not in caplog.text


def test_in_dev_mode_without_a_mail_server_the_code_goes_to_the_log(monkeypatch, caplog):
    monkeypatch.setattr(settings, "DEV_MODE", True)
    with caplog.at_level("WARNING", logger="mailer"):
        send_login_code("user@example.com", "123456")
    assert "123456" in caplog.text
    assert FakeSMTP.sent == []


def test_sends_the_code_through_the_configured_server(monkeypatch):
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("SMTP_USER", "mailer")
    monkeypatch.setenv("SMTP_PASSWORD", "secret")
    monkeypatch.setenv("SMTP_FROM", "app@example.com")

    send_login_code("user@example.com", "123456")

    address, credentials, message, to_addrs = FakeSMTP.sent[0]
    assert to_addrs == ["user@example.com"]  # the envelope, not the To header, decides who gets the code
    assert FakeSMTP.tls_context.verify_mode == ssl.CERT_REQUIRED  # the mail server's certificate is checked
    assert address == ("smtp.example.com", 587)
    assert credentials == ("mailer", "secret")
    assert message["To"] == "user@example.com" and message["From"] == "app@example.com"
    assert "123456" in message["Subject"] and "123456" in message.get_content()


@pytest.mark.parametrize("error", [OSError("no route"), smtplib.SMTPException("rejected")])
def test_a_failed_send_becomes_a_mail_error(monkeypatch, error):
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    FakeSMTP.fail_with = error
    with pytest.raises(MailError):
        send_login_code("user@example.com", "123456")


def test_a_malformed_port_is_a_mail_error_too(monkeypatch):
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("SMTP_PORT", "smtp")
    with pytest.raises(MailError, match="SMTP_PORT"):
        send_login_code("user@example.com", "123456")
    assert FakeSMTP.sent == []


def test_dependency_returns_the_real_sender():
    assert mailer.get_mailer() is send_login_code
