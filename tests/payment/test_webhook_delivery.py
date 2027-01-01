from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from src.domain.entities.payment.webhook_delivery import WebhookDelivery
from src.infrastructure.workers import webhook_worker as webhooks


@pytest.fixture
def delivery(monkeypatch):
    row = WebhookDelivery(
        id=uuid4(),
        payment_id=uuid4(),
        status="processing",
        attempts=3,
        next_attempt_at=datetime.now(UTC) - timedelta(seconds=1),
        hook_url="https://example.org/hook",
        payload={"status": "succeeded"},
    )
    session = MagicMock()
    session.__aenter__.return_value = session
    result = MagicMock()
    result.scalar_one_or_none.return_value = row
    session.execute = AsyncMock(return_value=result)
    monkeypatch.setattr(webhooks, "async_session", lambda: session)
    return row


async def test_expired_last_attempt_cannot_send_again(delivery):
    client = MagicMock(post=AsyncMock(return_value=MagicMock()))
    await webhooks.deliver_one(client)
    client.post.assert_not_awaited()
    assert delivery.status == "failed"
    assert delivery.attempts == 3
    assert delivery.next_attempt_at is None


@pytest.mark.parametrize(
    ("status", "attempts", "success"),
    [("processing", 2, True), ("failed", 3, True), ("delivered", 3, False)],
)
async def test_stale_result_does_not_overwrite_delivery(
    delivery, status, attempts, success
):
    delivery.status = status
    await webhooks.update_delivery(delivery.id, success=success, attempts=attempts)
    assert delivery.status == status


async def test_expired_second_attempt_can_still_succeed(delivery):
    delivery.attempts = 2
    claimed = await webhooks.claim_delivery()
    assert claimed["attempts"] == 3
    await webhooks.update_delivery(delivery.id, success=True, attempts=3)
    assert delivery.status == "delivered"
    assert delivery.delivered_at is not None
    assert delivery.next_attempt_at is None


@pytest.mark.parametrize(("attempt", "delay"), [(1, 30), (2, 60), (3, None)])
async def test_failed_delivery_schedule(delivery, attempt, delay):
    delivery.attempts = attempt
    before = datetime.now(UTC)
    await webhooks.update_delivery(
        delivery.id, success=False, attempts=attempt, error="HTTP 503"
    )
    assert delivery.last_error == "HTTP 503"
    if delay is None:
        assert delivery.status == "failed"
        assert delivery.next_attempt_at is None
    else:
        assert delivery.status == "pending"
        scheduled_at = delivery.next_attempt_at - timedelta(seconds=delay)
        assert before <= scheduled_at <= datetime.now(UTC)
