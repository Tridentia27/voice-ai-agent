"""Patient email confirmations via SMTP.

Pure stdlib (smtplib/email), same reasoning as sms.py: imports cleanly across both the agent's
and the server's venvs, no extra dependency to install in either one. Works with any SMTP
relay (Gmail app password, SendGrid/Mailgun/SES SMTP, etc.) — just point the env vars at it.
"""

from __future__ import annotations

import os
import smtplib
from email.message import EmailMessage


class EmailSendError(Exception):
    pass


def send_email(to_addr: str, subject: str, body: str) -> None:
    # Every failure mode below — missing config or the actual SMTP conversation — normalizes to
    # EmailSendError, so every caller only ever needs to handle one exception type to keep an
    # email failure from blocking a booking that already succeeded.
    try:
        host = os.environ["SMTP_HOST"]
        port = int(os.environ.get("SMTP_PORT", "587"))
        username = os.environ["SMTP_USERNAME"]
        password = os.environ["SMTP_PASSWORD"]
    except KeyError as e:
        raise EmailSendError(f"Email isn't configured (missing {e}); can't email {to_addr}") from e
    from_addr = os.environ.get("SMTP_FROM", username)

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = from_addr
    msg["To"] = to_addr
    msg.set_content(body)

    try:
        with smtplib.SMTP(host, port, timeout=10) as server:
            server.starttls()
            server.login(username, password)
            server.send_message(msg)
    except (smtplib.SMTPException, OSError) as e:
        raise EmailSendError(f"Email send to {to_addr} failed: {e}") from e
