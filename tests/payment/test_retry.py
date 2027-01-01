from unittest.mock import AsyncMock, Mock

import pytest

from src.infrastructure.messaging.payment_consumer import route_failed_message


@pytest.mark.parametrize(
    ("count", "queue"),
    [(0, "payments.retry"), (1, "payments.retry.2"), (2, "payments.dlq")],
)
async def test_retry_routing(count, queue):
    message = Mock(
        body=b"{}",
        headers={"x-retry-count": count},
        message_id="test",
        content_type="application/json",
    )
    broker = Mock(publish=AsyncMock())
    await route_failed_message(message, broker)
    broker.publish.assert_awaited_once_with(
        message.body,
        queue=queue,
        headers={"x-retry-count": count + 1},
        message_id=message.message_id,
        content_type=message.content_type,
        persist=True,
        mandatory=True,
    )


async def test_failed_retry_publication_propagates_to_faststream():
    broker = Mock(publish=AsyncMock(side_effect=RuntimeError("Publish failed")))
    message = Mock(headers={})
    with pytest.raises(RuntimeError, match="Publish failed"):
        await route_failed_message(message, broker)
