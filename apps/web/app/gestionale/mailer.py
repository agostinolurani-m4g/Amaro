"""Invio email dal gestionale (SMTP da env), a nome della società attiva.

Una connessione SMTP per tutto un invio multiplo. Gli indirizzi non validi vengono saltati.
Nei test lo SMTP vero è bloccato da `tests/_no_real_email.py`.
"""
from __future__ import annotations

import logging
import re
import smtplib
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import formataddr

from ..config import settings
from .models import Organization

logger = logging.getLogger(__name__)

_EMAIL_RE = re.compile(r"^[^@\s,;<>]+@[^@\s,;<>]+\.[A-Za-z]{2,}$")


def valid_email(value: str | None) -> bool:
    return bool(value) and bool(_EMAIL_RE.match(value.strip()))


def smtp_configured() -> bool:
    return bool(settings.smtp_host and settings.smtp_from)


@dataclass
class OutgoingEmail:
    to: str
    subject: str
    body: str


@dataclass
class SendResult:
    sent: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)  # indirizzi non validi

    @property
    def ok(self) -> bool:
        return not self.failed and bool(self.sent)


def _open_connection() -> smtplib.SMTP:
    if settings.smtp_use_ssl:
        server: smtplib.SMTP = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=15)
    else:
        server = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15)
        if settings.smtp_use_tls:
            server.starttls()
    if settings.smtp_user and settings.smtp_password:
        server.login(settings.smtp_user, settings.smtp_password)
    return server


def _build(org: Organization | None, mail: OutgoingEmail) -> EmailMessage:
    message = EmailMessage()
    message["Subject"] = mail.subject
    sender_name = org.name if org else settings.app_name
    message["From"] = formataddr((sender_name, settings.smtp_from or ""))
    message["To"] = mail.to.strip()
    if org and valid_email(org.email):
        message["Reply-To"] = org.email.strip()
    message.set_content(mail.body)
    return message


def send_many(org: Organization | None, mails: list[OutgoingEmail]) -> SendResult:
    result = SendResult()
    valid = []
    for mail in mails:
        if valid_email(mail.to):
            valid.append(mail)
        else:
            result.skipped.append(mail.to or "")
    if not valid:
        return result
    if not smtp_configured():
        logger.warning("SMTP non configurato: %d email non inviate.", len(valid))
        result.failed.extend(m.to for m in valid)
        return result
    try:
        server = _open_connection()
    except Exception:
        logger.exception("Connessione SMTP non riuscita")
        result.failed.extend(m.to for m in valid)
        return result
    try:
        for mail in valid:
            try:
                server.send_message(_build(org, mail))
                result.sent.append(mail.to)
            except Exception:
                logger.exception("Invio non riuscito a %s", mail.to)
                result.failed.append(mail.to)
    finally:
        try:
            server.quit()
        except Exception:
            pass
    return result


def send_one(org: Organization | None, to: str, subject: str, body: str) -> bool:
    return send_many(org, [OutgoingEmail(to=to, subject=subject, body=body)]).ok
