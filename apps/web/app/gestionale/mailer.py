"""Invio email del gestionale (SMTP da settings, come il resto del sito)."""
from __future__ import annotations

import logging
import smtplib
from email.message import EmailMessage

from ..config import settings

logger = logging.getLogger(__name__)


def smtp_configured() -> bool:
    return bool(settings.smtp_host and settings.smtp_from)


def split_subject(body: str, default_subject: str) -> tuple[str, str]:
    """Se la prima riga è 'Oggetto: …' la usa come subject e la toglie dal corpo."""
    lines = body.strip().splitlines()
    if lines and lines[0].lower().startswith("oggetto:"):
        return lines[0].split(":", 1)[1].strip() or default_subject, "\n".join(lines[1:]).strip()
    return default_subject, body.strip()


def send_bulk(messages: list[tuple[str, str, str]]) -> int:
    """messages: [(to, subject, body)]. Una sola connessione SMTP; ritorna quante inviate."""
    if not smtp_configured() or not messages:
        return 0
    sent = 0
    server = None
    try:
        if settings.smtp_use_ssl:
            server = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=20)
        else:
            server = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=20)
            if settings.smtp_use_tls:
                server.starttls()
        if settings.smtp_user and settings.smtp_password:
            server.login(settings.smtp_user, settings.smtp_password)
        for to_addr, subject, body in messages:
            msg = EmailMessage()
            msg["Subject"] = subject
            msg["From"] = settings.smtp_from
            msg.set_content(body)
            try:
                msg["To"] = to_addr
                server.send_message(msg)
                sent += 1
            except (smtplib.SMTPException, ValueError):
                # ValueError: indirizzo con CR/LF o malformato (dati dal form pubblico)
                logger.exception("Invio fallito a %r", to_addr)
    except (OSError, smtplib.SMTPException):
        logger.exception("Connessione SMTP fallita")
    finally:
        if server is not None:
            try:
                server.quit()
            except Exception:  # noqa: BLE001
                pass
    return sent
