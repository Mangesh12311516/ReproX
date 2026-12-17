import asyncio
import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from uuid import UUID

import httpx
import pytest
from fastapi import FastAPI, Response

from demo import order_service, payment_service
from sdk.context import get_context
from sdk.http_client import captured_post
from sdk.middleware import CaptureMiddleware

pytestmark = pytest.mark.asyncio
ORDER = {"order_id": "private-order", "product": "private-product", "amount": 5001}


def incidents(capsys):
    prefix = "[REPROX] Incident captured: "
    output = capsys.readouterr().out
    assert "private" not in output
    return [
        json.loads(line.removeprefix(prefix))
        for line in output.splitlines() if line.startswith(prefix)
    ]


def local_client(app, **options):
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, **options), base_url="http://test"
    )


def route_payment(monkeypatch, transport):
    def payment_client(**kwargs):
        return httpx.AsyncClient(transport=transport, **kwargs)

    monkeypatch.setattr(order_service, "httpx", SimpleNamespace(AsyncClient=payment_client))


@pytest.mark.parametrize(("amount", "status"), [(5000, 200), (5001, 500), (0, 422)])
async def test_checkout(monkeypatch, capsys, amount, status):
    route_payment(monkeypatch, httpx.ASGITransport(app=payment_service.app))
    async with local_client(order_service.app) as client:
        response = await client.post(
            "/checkout?token=private-query",
            json={**ORDER, "amount": amount},
            headers={"Authorization": "private-header"},
        )
        assert get_context() is None

    assert response.status_code == status
    request_id = response.headers["X-Request-ID"]
    assert UUID(request_id).version == 4
    if status == 200:
        assert response.json()["order_status"] == "confirmed"
        assert response.json()["payment"]["payment_status"] == "success"
    if status != 500:
        assert incidents(capsys) == []
        return

    assert response.json() == {"detail": "Checkout failed due to payment error"}
    incident, = incidents(capsys)
    assert incident["request_id"] == request_id
    assert datetime.fromisoformat(incident["timestamp"]).utcoffset() == timedelta(0)
    assert incident["service"] == "order-service"
    assert incident["method"] == "POST"
    assert incident["path"] == "/checkout"
    assert incident["observed_status"] == 500
    assert incident["exception_type"] is None
    assert incident["duration_ms"] >= 0
    payment, = incident["dependencies"]
    assert payment.pop("duration_ms") >= 0
    assert payment == {
        "method": "POST", "host": "127.0.0.1", "port": 8002, "path": "/pay",
        "status": 503, "exception_type": None,
    }


@pytest.mark.parametrize("propagate", [True, False])
async def test_connection_failure(monkeypatch, capsys, propagate):
    error = httpx.ConnectError("private-error")

    def fail(request):
        raise error

    route_payment(monkeypatch, httpx.MockTransport(fail))
    async with local_client(order_service.app, raise_app_exceptions=propagate) as client:
        if propagate:
            with pytest.raises(httpx.ConnectError) as caught:
                await client.post("/checkout", json=ORDER)
            assert caught.value is error
        else:
            response = await client.post("/checkout", json=ORDER)
            assert response.status_code == 500
            assert "X-Request-ID" not in response.headers
        assert get_context() is None

    incident, = incidents(capsys)
    assert incident["observed_status"] is None
    assert incident["exception_type"] == "ConnectError"
    payment, = incident["dependencies"]
    assert payment["status"] is None
    assert payment["exception_type"] == "ConnectError"


async def test_concurrent_requests(capsys):
    app = FastAPI()
    app.add_middleware(CaptureMiddleware, service_name="test")
    barrier = asyncio.Barrier(2)

    async def respond(request):
        await asyncio.wait_for(barrier.wait(), timeout=3)
        return httpx.Response(503, text="private-response")

    @app.get("/{name}")
    async def endpoint(name: str):
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            response = await captured_post(
                client, f"https://private:private@example.test/{name}?private=1"
            )
            assert response.text == "private-response"
        return Response(status_code=response.status_code)

    async with local_client(app) as client:
        first, second = await asyncio.gather(client.get("/one"), client.get("/two"))

    records = incidents(capsys)
    assert len(records) == 2
    by_id = {record["request_id"]: record for record in records}
    assert len(by_id) == 2
    for response in (first, second):
        record = by_id[response.headers["X-Request-ID"]]
        dependency, = record["dependencies"]
        assert dependency["path"] == record["path"] == response.request.url.path
        assert dependency["host"] == "example.test"
        assert dependency["port"] == 443
