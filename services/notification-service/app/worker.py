"""Worker entrypoint: `python -m app.worker` (same image as the API)."""

import asyncio

import httpx
from sqlalchemy.ext.asyncio import create_async_engine

from app.channels.senders import ConsoleSmsSender, SmtpEmailSender
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.events.broker import Worker
from app.services.notifier import Notifier
from app.services.recipients import RecipientClient


async def main() -> None:
    s = get_settings()
    configure_logging(s.log_level)
    engine = create_async_engine(s.database_url, pool_pre_ping=True)
    async with httpx.AsyncClient(timeout=s.http_timeout_seconds) as http:
        notifier = Notifier(
            engine,
            RecipientClient(http, s.auth_service_url, s.service_client_id, s.service_client_secret),
            SmtpEmailSender(s.smtp_host, s.smtp_port, s.mail_from),
            ConsoleSmsSender(),
            max_attempts=s.max_attempts,
            backoff=s.send_backoff_seconds,
        )
        try:
            await Worker(notifier, s.rabbitmq_url, s.max_message_retries).run()
        finally:
            await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
