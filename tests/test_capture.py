import asyncio
import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi import FastAPI, Response

from backend.main import app as backend
from storage.local import store
from sdk.sanitizer import Limits, sanitize
from demo import order_service, payment_service
from sdk.context import get_context
from sdk.http_client import captured_post
from sdk.middleware import CaptureMiddleware

pytestmark = pytest.mark.asyncio
ORDER = {"order_id": "private-order", "product": "private-product", "amount": 5001}


@pytest.fixture(autouse=True)
def isolated_storage(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "directory", tmp_path / "incidents")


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
        assert store.list() == []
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
    capsule = store.get(incident["request_id"])
    assert capsule.observed_status is None
    assert capsule.response_body.data is None
    assert capsule.dependencies[0].exception_type == "ConnectError"
    assert capsule.replay_blockers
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
        return httpx.Response(503 if request.url.path == "/one" else 502, text="private-response")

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
        assert dependency["path"] == record["path"] == "[omitted]"
        saved = store.get(record["request_id"])
        assert saved.dependencies[0].status == dependency["status"] == response.status_code
        assert response.request.url.path not in saved.model_dump_json()
        assert dependency["host"] is None
        assert dependency["port"] is None


async def test_capsule_and_retrieval(monkeypatch, capsys):
    route_payment(monkeypatch, httpx.ASGITransport(app=payment_service.app))
    order = dict(order_id="ORD-42", product="Gift Box", amount=7000)
    async with local_client(order_service.app) as client:
        for extras in ({}, {"card_number": "private-card", "password": "private-password",
                            "private-key": {"token": "private-token"}}):
            result = await client.post("/checkout?private-query", json={**order, **extras},
                                       headers={"cookie": "private-cookie"})
            assert result.status_code == 500
            identifier = result.headers["x-request-id"]
            capsule = store.get(identifier)
            assert capsule.request_body.data == order
            assert capsule.app_version == order_service.app.version
            assert capsule.response_body.data == result.json()
            assert bool(capsule.replay_blockers) == bool(extras)
            payment, = capsule.dependencies
            assert payment.sequence == 1
            assert payment.request_body.data == {"order_id": "ORD-42", "amount": 7000}
            assert payment.response_body.data == {"detail": "Payment gateway unavailable"}
            assert payment.status == 503
            assert "private" not in capsule.model_dump_json()

    assert len(incidents(capsys)) == 2
    assert len(list(store.directory.glob("*.json"))) == 2
    async with local_client(backend) as client:
        listed = await client.get("/incidents?limit=1")
        assert listed.json() == [capsule.summary.model_dump(mode="json")]
        detail = await client.get(f"/incidents/{identifier}")
        assert detail.json() == capsule.model_dump(mode="json")
        assert (await client.get(f"/incidents/{uuid4()}")).status_code == 404
        assert (await client.get("/incidents/invalid")).status_code == 422
        assert (await client.get("/incidents?limit=101")).status_code == 422
        assert (await client.get("/health")).status_code == 200
        assert (await client.get("/")).status_code == 200
    with pytest.raises(ValueError):
        store.get("../outside")


async def test_nested_policy():
    value = {"items": [{"name": "Gift", "token": "private"}, {"name": "extra"}]}
    rule = {"items": [{"name": str}]}
    result = sanitize(value, rule, Limits(items=1))
    assert result.data == {"items": [{"name": "Gift"}]}
    assert len(result.limitations) == 2
    assert "private" not in result.model_dump_json()
    assert sanitize(value, rule, Limits(depth=1)).data == {"items": [None, None]}
    assert sanitize({"product": "4111 1111 1111 1111"}, {"product": str}).data == {}


async def test_large_checkout(monkeypatch):
    route_payment(monkeypatch, httpx.ASGITransport(app=payment_service.app))
    async with local_client(order_service.app) as client:
        response = await client.post("/checkout", json={**ORDER, "extra": "a" * 20000})
    assert response.status_code == 500
    body = store.get(response.headers["x-request-id"]).request_body
    assert body.data is None and body.limitations == ["body too large"]


async def test_storage_failure(monkeypatch):
    def broken(capsule):
        raise OSError("disk full")

    monkeypatch.setattr(store, "save", broken)
    route_payment(monkeypatch, httpx.ASGITransport(app=payment_service.app))
    async with local_client(order_service.app) as client:
        result = await client.post("/checkout", json=ORDER)
        assert result.status_code == 500
        assert result.json() == {"detail": "Checkout failed due to payment error"}
        error = httpx.ConnectError("offline")

        def fail(request):
            raise error

        route_payment(monkeypatch, httpx.MockTransport(fail))
        with pytest.raises(httpx.ConnectError) as caught:
            await client.post("/checkout", json=ORDER)
        assert caught.value is error
        assert get_context() is None


async def test_streaming_response_and_binary_request():
    from fastapi import Request
    from starlette.responses import StreamingResponse

    app = FastAPI()
    app.add_middleware(CaptureMiddleware, service_name="stream-test")

    @app.post("/checkout")
    async def stream(request: Request):
        assert await request.body() == b"binary"
        return StreamingResponse(iter([b"first", b"second"]), status_code=503,
                                 media_type="application/json")

    async with local_client(app) as client:
        response = await client.post("/checkout", content=b"binary",
                                     headers={"Content-Type": "application/octet-stream"})
    assert response.content == b"firstsecond"
    capsule = store.get(response.headers["x-request-id"])
    assert capsule.request_body.limitations == ["unsupported media type"]
    assert capsule.response_body.limitations == ["streaming body"]


async def test_call_order():
    app = FastAPI()
    app.add_middleware(CaptureMiddleware, service_name="order-test")
    second_called = asyncio.Event()

    async def pay(request):
        if json.loads(request.content)["amount"] == 1:
            await asyncio.wait_for(second_called.wait(), timeout=3)
        else:
            second_called.set()
        return httpx.Response(503, json={"detail": "Payment gateway unavailable",
                                         "token": "private"})

    @app.post("/checkout")
    async def checkout():
        async with httpx.AsyncClient(transport=httpx.MockTransport(pay)) as client:
            await asyncio.gather(*(
                captured_post(client, order_service.PAYMENT_URL + "?private",
                              json={"amount": number, "order_id": "X", "password": "private"})
                for number in (1, 2)
            ))
        return Response(status_code=500)

    async with local_client(app) as client:
        response = await client.post("/checkout")
    capsule = store.get(response.headers["x-request-id"])
    assert [d.sequence for d in capsule.dependencies] == [1, 2]
    assert [d.request_body.data["amount"] for d in capsule.dependencies] == [1, 2]
    assert "private" not in capsule.model_dump_json()


async def test_incomplete_payment_response(monkeypatch):
    def pay(request):
        return httpx.Response(503, json={"detail": "private arbitrary error"})

    route_payment(monkeypatch, httpx.MockTransport(pay))
    async with local_client(order_service.app) as client:
        response = await client.post("/checkout", json=ORDER)
    capsule = store.get(response.headers["x-request-id"])
    assert capsule.dependencies[0].response_body.data == {}
    assert capsule.replay_blockers
    assert "private arbitrary error" not in capsule.model_dump_json()


async def test_atomic_write_failure(monkeypatch):
    from pathlib import Path

    route_payment(monkeypatch, httpx.ASGITransport(app=payment_service.app))
    async with local_client(order_service.app) as client:
        result = await client.post("/checkout", json=ORDER)
    identifier = result.headers["x-request-id"]
    original = store.get(identifier)

    def fail_replace(source, target):
        raise OSError("replace failed")

    monkeypatch.setattr(Path, "replace", fail_replace)
    with pytest.raises(OSError):
        store.save(original.model_copy(update={"service": "replacement"}))
    assert store.get(identifier) == original
    assert len(list(store.directory.iterdir())) == 1
