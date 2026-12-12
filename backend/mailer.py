"""Sends the one-time sign-in code. Behind a dependency so tests never send mail."""
import logging
import os
import smtplib
import ssl
from email.message import EmailMessage

import settings

logger = logging.getLogger(__name__)

SMTP_TIMEOUT_SECONDS = 15


class MailError(Exception):
    pass


def send_login_code(email: str, code: str) -> None:
    host = os.getenv("SMTP_HOST")
    if not host:
        if not settings.DEV_MODE:
            # A code in the log would let anyone who can read logs sign in as anyone.
            logger.error("Cannot send sign-in codes: set SMTP_HOST, or DEV_MODE=1 when running locally.")
            raise MailError("Email is not set up on this server")
        logger.warning("Sign-in code for %s: %s  (DEV_MODE: not emailed)", email, code)
        return

    message = EmailMessage()
    message["Subject"] = f"Your sign-in code: {code}"
    message["From"] = os.getenv("SMTP_FROM", "no-reply@localhost")
    message["To"] = email
    message.set_content(
        f"Your sign-in code is {code}.\n\n"
        "It works once and expires in 10 minutes. If you did not ask for it, ignore this email."
    )
    try:
        port = int(os.getenv("SMTP_PORT", "587"))
    except ValueError:
        logger.error("Cannot send sign-in codes: SMTP_PORT is not a number.")
        raise MailError("SMTP_PORT is not a number") from None
    try:
        with smtplib.SMTP(host, port, timeout=SMTP_TIMEOUT_SECONDS) as smtp:
            # With a context the server's certificate is checked; without one it is not.
            smtp.starttls(context=ssl.create_default_context())
            if os.getenv("SMTP_USER"):
                smtp.login(os.environ["SMTP_USER"], os.getenv("SMTP_PASSWORD", ""))
            # Explicit recipient: never let the To header decide who receives a code.
            smtp.send_message(message, to_addrs=[email])
    except (OSError, smtplib.SMTPException) as exc:
        logger.error("Could not send the sign-in code: %s", exc)
        raise MailError(str(exc)) from exc


def get_mailer():
    """FastAPI dependency so tests can swap in a fake mailer."""
    return send_login_code
