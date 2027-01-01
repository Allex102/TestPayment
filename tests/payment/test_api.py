from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from src.config import settings
from src.domain.value_objects.enum import Status
from src.main import app
from src.presentation.dependencies.payment import get_payment_repo
from src.presentation.dependencies.payment import payment as dependencies

URL = "/api/v1/payments"
BODY = {
    "payment_sum": "10.50",
    "currency": "RUB",
    "description": "test",
    "meta": {},
    "webhook_url": "https://example.org/hook",
}
AUTH = {"X-API-Key": settings.API_KEY}


@pytest.fixture
async def api(monkeypatch):
    repo = AsyncMock()
    repo.get_by_idempotency_key.return_value = None

    async def save(payment):
        payment.created_at = datetime.now(UTC)
        repo.get_by_id.return_value = payment
        repo.get_by_idempotency_key.return_value = payment
        return payment

    repo.create_with_outbox.side_effect = save
    monkeypatch.setitem(app.dependency_overrides, get_payment_repo, lambda: repo)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        yield client


async def test_payment_contract(api):
    headers = {**AUTH, "Idempotency-Key": str(uuid4())}
    result = await api.post(URL, json=BODY, headers=headers)
    assert result.status_code == 202
    assert result.json()["status"] == "pending"
    details = await api.get(f"{URL}/{result.json()['payment_id']}", headers=AUTH)
    assert details.status_code == 200
    assert details.json()["webhook_url"] == BODY["webhook_url"]
    assert details.json()["processed_at"] is None
    assert (await api.post(URL, json=BODY, headers=headers)).status_code == 409


async def test_required_headers(api):
    assert (await api.post(URL, json=BODY)).status_code == 401
    assert (await api.get(f"{URL}/{uuid4()}")).status_code == 401
    assert (await api.post(URL, json=BODY, headers=AUTH)).status_code == 422


@pytest.mark.parametrize("path_size", [340, 400])
async def test_length_checked_after_webhook_url_encoding(api, path_size):
    # Percent-encoding expands each of these characters to six ASCII bytes.
    body = {**BODY, "webhook_url": "https://example.org/hook/" + "а" * path_size}
    result = await api.post(
        URL, json=body, headers={**AUTH, "Idempotency-Key": str(uuid4())}
    )
    assert result.status_code == 422


async def test_commit_failure_cannot_return_accepted(monkeypatch):
    session = AsyncMock()
    session.commit.side_effect = RuntimeError("Commit failed")
    session.__aenter__.return_value = session
    monkeypatch.setattr(dependencies, "async_session", lambda: session)

    repo = AsyncMock()
    repo.get_by_idempotency_key.return_value = None
    repo.create_with_outbox.return_value = SimpleNamespace(
        id=uuid4(), status=Status.PENDING, created_at=datetime.now(UTC)
    )
    monkeypatch.setattr(
        dependencies, "SQLAlchemyPaymentRepository", lambda **kwargs: repo
    )

    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        result = await client.post(
            URL, json=BODY, headers={**AUTH, "Idempotency-Key": str(uuid4())}
        )

    session.commit.assert_awaited_once()
    session.rollback.assert_awaited_once()
    assert result.status_code == 500
