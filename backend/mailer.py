"""Sends the one-time sign-in code. Behind a dependency so tests never send mail."""
import logging
import os
import smtplib
from email.message import EmailMessage

logger = logging.getLogger(__name__)

SMTP_TIMEOUT_SECONDS = 15


class MailError(Exception):
    pass


def send_login_code(email: str, code: str) -> None:
    host = os.getenv("SMTP_HOST")
    if not host:
        # No mail server configured (local development): the code goes to the server log instead.
        logger.warning("Sign-in code for %s: %s  (set SMTP_HOST to send real email)", email, code)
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
        with smtplib.SMTP(host, int(os.getenv("SMTP_PORT", "587")), timeout=SMTP_TIMEOUT_SECONDS) as smtp:
            smtp.starttls()
            if os.getenv("SMTP_USER"):
                smtp.login(os.environ["SMTP_USER"], os.getenv("SMTP_PASSWORD", ""))
            smtp.send_message(message)
    except (OSError, smtplib.SMTPException) as exc:
        logger.error("Could not send the sign-in code: %s", exc)
        raise MailError(str(exc)) from exc


def get_mailer():
    """FastAPI dependency so tests can swap in a fake mailer."""
    return send_login_code
