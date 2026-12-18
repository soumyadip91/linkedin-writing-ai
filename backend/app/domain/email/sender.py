"""Transactional email delivery.

`SmtpEmailSender` is used in every real environment (local development uses Mailpit, an SMTP
catcher started by Docker Compose). `MemoryEmailSender` exists only for automated tests and is
rejected by configuration validation outside APP_ENV=test.
"""

from __future__ import annotations

import asyncio
import smtplib
from dataclasses import dataclass, field
from email.message import EmailMessage
from functools import lru_cache
from typing import Protocol

from app.core.config import EmailBackend, get_settings
from app.core.logging import get_logger

log = get_logger(__name__)


@dataclass(frozen=True)
class OutgoingEmail:
    to: str
    subject: str
    text_body: str


class EmailSender(Protocol):
    async def send(self, message: OutgoingEmail) -> None: ...


class EmailDeliveryError(Exception):
    pass


class SmtpEmailSender:
    async def send(self, message: OutgoingEmail) -> None:
        await asyncio.to_thread(self._send_sync, message)

    def _send_sync(self, message: OutgoingEmail) -> None:
        s = get_settings()
        msg = EmailMessage()
        msg["From"] = s.email_from
        msg["To"] = message.to
        msg["Subject"] = message.subject
        msg.set_content(message.text_body)
        try:
            with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=10) as smtp:
                if s.smtp_starttls:
                    smtp.starttls()
                if s.smtp_username and s.smtp_password:
                    smtp.login(s.smtp_username, s.smtp_password.get_secret_value())
                smtp.send_message(msg)
        except (OSError, smtplib.SMTPException) as exc:
            log.error("email_delivery_failed", error_type=type(exc).__name__, subject=message.subject)
            raise EmailDeliveryError("Email could not be delivered") from exc


@dataclass
class MemoryEmailSender:
    outbox: list[OutgoingEmail] = field(default_factory=list)

    async def send(self, message: OutgoingEmail) -> None:
        self.outbox.append(message)


@lru_cache
def get_email_sender() -> EmailSender:
    if get_settings().email_backend is EmailBackend.MEMORY:
        return MemoryEmailSender()
    return SmtpEmailSender()
