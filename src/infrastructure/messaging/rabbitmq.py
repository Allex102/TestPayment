from faststream.rabbit import Channel, RabbitBroker, RabbitQueue

from src.config.base import rabbitmq_settings

QUEUE_NAME = "payments.new"


def create_broker() -> RabbitBroker:
    return RabbitBroker(
        rabbitmq_settings.RABBITMQ_URL,
        default_channel=Channel(
            prefetch_count=1, publisher_confirms=True, on_return_raises=True
        ),
    )


class RabbitMQClient:
    def __init__(self) -> None:
        self.broker = create_broker()

    async def connect(self) -> None:
        await self.broker.connect()
        await self.broker.declare_queue(RabbitQueue(QUEUE_NAME, durable=True))

    async def publish(self, body: bytes, *, event_id: str, event_type: str) -> None:
        await self.broker.publish(
            body,
            queue=QUEUE_NAME,
            message_id=event_id,
            message_type=event_type,
            content_type="application/json",
            persist=True,
            mandatory=True,
        )

    async def close(self) -> None:
        await self.broker.stop()
