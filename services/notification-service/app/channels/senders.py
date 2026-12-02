"""Delivery channels behind one protocol (T-10): SMTP email (MailHog locally) and a console SMS adapter."""

from email.message import EmailMessage
from typing import Protocol

import aiosmtplib
import structlog

log = structlog.get_logger()


class Sender(Protocol):
    async def send(self, to: str, subject: str | None, body: str) -> None: ...


class SmtpEmailSender:
    def __init__(self, host: str, port: int, mail_from: str, timeout: float = 5.0) -> None:
        self.host, self.port, self.mail_from, self.timeout = host, port, mail_from, timeout

    async def send(self, to: str, subject: str | None, body: str) -> None:
        msg = EmailMessage()
        msg["From"] = self.mail_from
        msg["To"] = to
        msg["Subject"] = subject or ""
        msg.set_content("This message needs an HTML-capable mail client.")
        msg.add_alternative(body, subtype="html")
        await aiosmtplib.send(msg, hostname=self.host, port=self.port, timeout=self.timeout)


class ConsoleSmsSender:
    """FR-NOT-4: SMS are written to the log locally (never the number or text in full)."""

    async def send(self, to: str, subject: str | None, body: str) -> None:
        log.info("sms.sent", toLast4=to[-4:], length=len(body))
