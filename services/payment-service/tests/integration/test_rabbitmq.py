"""Real-broker round trip (optional): topology, consumer → auto refund, outbox relay → published message.

Uses RABBITMQ_TEST_URL if set, else starts a throwaway rabbitmq container via Docker; skips if neither works.
"""

import asyncio
import json
import os
import shutil
import socket
import subprocess
import uuid
from datetime import UTC, datetime

import aio_pika
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.events.messaging import EXCHANGE, POLICY_CANCELLED_QUEUE, RabbitRuntime, relay_once
from tests.conftest import CUSTOMER_A, key_header
from tests.integration.test_payments_api import cancelled


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="module")
def rabbit_url():
    if url := os.environ.get("RABBITMQ_TEST_URL"):
        yield url
        return
    docker = shutil.which("docker")
    if not docker or subprocess.run([docker, "info"], capture_output=True, timeout=30).returncode != 0:
        pytest.skip("Docker not available and RABBITMQ_TEST_URL not set")
    port = _free_port()
    name = f"payment-test-rabbit-{uuid.uuid4().hex[:8]}"
    subprocess.run(
        [
            docker,
            "run",
            "-d",
            "--rm",
            "--name",
            name,
            "-p",
            f"127.0.0.1:{port}:5672",
            "rabbitmq:3.13.7-alpine",
        ],
        check=True,
        capture_output=True,
        timeout=300,
    )
    url = f"amqp://guest:guest@127.0.0.1:{port}/"
    try:
        for _ in range(90):  # wait for the broker to accept AMQP connections
            try:
                conn = asyncio.run(aio_pika.connect(url, timeout=2))
                asyncio.run(conn.close()) if False else None
                break
            except Exception:
                subprocess.run([docker, "exec", name, "true"], capture_output=True, timeout=10)
                import time

                time.sleep(1)
        else:
            pytest.skip("RabbitMQ container did not become ready")
        yield url
    finally:
        subprocess.run([docker, "rm", "-f", name], capture_output=True, timeout=60)


async def test_consumer_and_relay_against_real_broker(ctx, rabbit_url):
    svc = ctx.app.state.payment_service
    runtime = RabbitRuntime(rabbit_url)
    await runtime.start(svc.on_policy_cancelled)
    try:
        assert runtime.healthy
        # a test listener bound to everything we publish
        conn = await aio_pika.connect(rabbit_url)
        channel = await conn.channel()
        exchange = await channel.get_exchange(EXCHANGE)
        listener = await channel.declare_queue(exclusive=True)
        await listener.bind(exchange, routing_key="payment.#")

        policy = ctx.upstreams.add()
        paid = await ctx.client.post(
            "/payments",
            json={"policyId": policy["id"], "method": "UPI", "paymentToken": "tok_mock_success"},
            headers={**ctx.auth(CUSTOMER_A, "CUSTOMER"), **key_header()},
        )
        assert paid.status_code == 201

        sessions = async_sessionmaker(ctx.engine, expire_on_commit=False)
        assert await relay_once(sessions, runtime.publisher, datetime.now(UTC)) == 1
        msg = await listener.get(timeout=10, fail=True)
        await msg.ack()
        assert msg.routing_key == "payment.succeeded"
        assert json.loads(msg.body)["data"]["paymentId"] == paid.json()["id"]

        # PolicyCancelled through the broker → automatic refund
        await exchange.publish(
            aio_pika.Message(
                json.dumps(cancelled(policy["id"], 50_000)).encode(), content_type="application/json"
            ),
            routing_key="policy.cancelled",
        )
        for _ in range(50):
            view = (
                await ctx.client.get(
                    f"/payments/{paid.json()['id']}", headers=ctx.auth(CUSTOMER_A, "CUSTOMER")
                )
            ).json()
            if view["refundedAmount"] == 50_000:
                break
            await asyncio.sleep(0.2)
        assert view["refundedAmount"] == 50_000
        queue = await channel.declare_queue(POLICY_CANCELLED_QUEUE, passive=True)
        assert queue.declaration_result.message_count == 0
        await conn.close()
    finally:
        await runtime.close()
