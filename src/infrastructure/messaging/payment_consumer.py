import asyncio
import json
import logging
import random
from datetime import UTC, datetime
from uuid import UUID

from faststream import AckPolicy
from faststream.rabbit import RabbitBroker, RabbitMessage, RabbitQueue
from sqlalchemy import select

from src.domain.entities.payment.payment import Payment
from src.domain.entities.payment.webhook_delivery import WebhookDelivery
from src.domain.value_objects.enum import Status
from src.infrastructure.messaging.rabbitmq import QUEUE_NAME, create_broker
from src.infrastructure.query.db_engine import async_session
from src.infrastructure.workers.webhook_worker import run_deliveries

logger = logging.getLogger(__name__)

RETRY_QUEUES = ("payments.retry", "payments.retry.2")
DLQ_NAME = "payments.dlq"

MAX_ATTEMPTS = len(RETRY_QUEUES) + 1
RETRY_DELAY_MS = 2000


async def process_payment(body: bytes) -> None:
    payload = json.loads(body)
    payment_id = UUID(payload["payment_id"])

    async with async_session() as session, session.begin():
        result = await session.execute(
            select(Payment).where(Payment.id == payment_id).with_for_update()
        )
        payment = result.scalar_one_or_none()

        if payment is None:
            raise ValueError(f"Payment {payment_id} not found")

        if payment.status != Status.PENDING:
            logger.info(
                "Skipping duplicate message: payment=%s, status=%s",
                payment.id,
                payment.status.value,
            )
            return

        await asyncio.sleep(random.uniform(2, 5))

        payment.status = Status.SUCCESS if random.random() < 0.9 else Status.FAILED

        payment.updated_at = datetime.now(UTC)
        if payment.hook_url:
            delivery = WebhookDelivery(
                payment_id=payment.id,
                hook_url=payment.hook_url,
                payload={
                    "event": "payment.status_changed",
                    "payment_id": str(payment.id),
                    "status": payment.status.value,
                },
                status="pending",
                attempts=0,
            )
            session.add(delivery)

        logger.info(
            "Payment %s processed with status %s",
            payment.id,
            payment.status.value,
        )


async def route_failed_message(message: RabbitMessage, broker: RabbitBroker) -> None:
    headers = dict(message.headers)
    previous = headers.get("x-retry-count", 0)
    # A malformed header must not cause an endless requeue.
    if not isinstance(previous, int) or previous < 0:
        previous = MAX_ATTEMPTS - 1
    attempt = previous + 1
    target = DLQ_NAME if attempt >= MAX_ATTEMPTS else RETRY_QUEUES[previous]
    headers["x-retry-count"] = attempt

    await broker.publish(
        message.body,
        queue=target,
        headers=headers,
        message_id=message.message_id,
        content_type=message.content_type or "application/json",
        persist=True,
        mandatory=True,
    )
    logger.warning("Attempt %s failed, routed to %s", attempt, target)


async def main() -> None:
    logging.basicConfig(level=logging.INFO)
    broker = create_broker()
    delivery_ready = asyncio.Event()

    @broker.subscriber(
        RabbitQueue(QUEUE_NAME, durable=True),
        # Keep JSON parsing inside process_payment so invalid bodies also reach DLQ.
        decoder=lambda msg: msg.body,
        ack_policy=AckPolicy.NACK_ON_ERROR,
        no_reply=True,
    )
    async def on_message(message: RabbitMessage) -> None:
        try:
            await process_payment(message.body)
        except Exception:
            logger.exception("Payment processing failed")
            # FastStream acknowledges only after the retry/DLQ publish succeeds.
            await route_failed_message(message, broker)
        else:
            delivery_ready.set()

    async with broker:
        for index, name in enumerate(RETRY_QUEUES):
            await broker.declare_queue(
                RabbitQueue(
                    name,
                    durable=True,
                    arguments={
                        "x-message-ttl": RETRY_DELAY_MS * 2**index,
                        "x-dead-letter-exchange": "",
                        "x-dead-letter-routing-key": QUEUE_NAME,
                    },
                )
            )
        await broker.declare_queue(RabbitQueue(DLQ_NAME, durable=True))
        await broker.start()
        logger.info("Payment consumer started; queue=%s", QUEUE_NAME)
        await run_deliveries(delivery_ready)


if __name__ == "__main__":
    asyncio.run(main())
