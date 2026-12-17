import asyncio
import json
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio

from backend.main import app
from demo import order_service, payment_service
from engine import replay as engine
from engine.mock_transport import RecordedTransport, ReplayMismatch
from sdk.context import RequestContext, get_context, request_context
from storage.local import store

pytestmark = pytest.mark.asyncio
ORDER = {"order_id": "ORD-99", "amount": 7500, "product": "Gift"}
PAY = {"order_id": "ORD-99", "amount": 7500}


def local(application):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=application),
                             base_url="http://local.test")


@pytest_asyncio.fixture
async def capsule(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "directory", tmp_path)

    async def no_network(*args, **kwargs):
        pytest.fail("Live HTTP transport reached")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", no_network)
    with monkeypatch.context() as capture:
        payment = SimpleNamespace(AsyncClient=lambda **kwargs: local(payment_service.app))
        capture.setattr(order_service, "httpx", payment)
        async with local(order_service.app) as client:
            response = await client.post("/checkout", json=ORDER)
        assert response.status_code == 500
    return store.get(response.headers["x-request-id"])


async def test_offline_api_concurrency(capsule):
    def snapshot():
        return {p.name: p.read_bytes() for p in store.directory.iterdir()}

    before = snapshot()
    async with local(app) as client:
        url = f"/replay/{capsule.request_id}"
        responses = await asyncio.gather(client.post(url), client.post(url))
        responses.append(await client.post(url))
        assert (await client.post("/replay/bad")).status_code == 422
        assert (await client.post(f"/replay/{uuid4()}")).status_code == 404

    assert len({r.json()["run_id"] for r in responses}) == 3
    for response in responses:
        assert response.status_code == 200
        result = response.json()
        assert result["outcome"] == "reproduced"
        assert result["actual_status"] == result["original_status"] == 500
        assert result["actual_body"] == capsule.response_body.model_dump()
        assert result["matched_count"] == result["recorded_count"] == 1
        assert result["matched_statuses"] == [503]
        assert result["unconsumed_count"] == 0
    assert snapshot() == before


async def test_healthy_payment_runs_real_checkout(capsule):
    call = capsule.dependencies[0]
    call.status = 200
    call.response_body.data = {**PAY, "payment_status": "success"}
    store.save(capsule)
    result = await engine.replay(capsule.request_id, store)
    assert result.outcome == "not_reproduced"
    assert result.actual_status == 200
    assert result.actual_body.data == {**ORDER, "order_status": "confirmed",
                                       "payment": call.response_body.data}


@pytest.mark.parametrize("method,url,body", [
    ("PUT", order_service.PAYMENT_URL, PAY),
    ("POST", "https://example.test/pay", PAY),
    ("POST", "http://127.0.0.1:8002/other", PAY),
    ("POST", order_service.PAYMENT_URL + "?token=secret", PAY),
    ("POST", order_service.PAYMENT_URL, dict(PAY, amount=3)),
    ("POST", order_service.PAYMENT_URL, dict(PAY, token="secret")),
])
async def test_refuse_unmatched(capsule, method, url, body):
    transport = RecordedTransport(capsule.dependencies)
    async with httpx.AsyncClient(transport=transport) as client:
        with pytest.raises(ReplayMismatch):
            await client.request(method, url, json=body)
    assert transport.remaining == 1 and transport.errors
    assert "secret" not in str(transport.errors)


async def test_order_and_extra_call(capsule):
    first = capsule.dependencies[0]
    second = first.model_copy(deep=True)
    second.sequence = 2
    second.status = 200
    second.response_body.data = {**PAY, "payment_status": "success"}
    transport = RecordedTransport([first, second])
    async with httpx.AsyncClient(transport=transport) as client:
        for status in (503, 200):
            response = await client.post(order_service.PAYMENT_URL, json=dict(reversed(PAY.items())))
            assert response.status_code == status
        with pytest.raises(ReplayMismatch, match="extra"):
            await client.post(order_service.PAYMENT_URL, json=PAY)
    assert transport.remaining == 0 and transport.errors


@pytest.mark.parametrize("change", ["unused", "wrong_request"])
async def test_mismatch(capsule, change):
    call = capsule.dependencies[0]
    if change == "unused":
        capsule.dependencies.append(call.model_copy(update={"sequence": 2}))
    else:
        call.request_body.data["amount"] += 1
    store.save(capsule)
    result = await engine.replay(capsule.request_id, store)
    assert result.outcome == "replay_mismatch"
    assert result.actual_status == (500 if change == "unused" else None)
    assert result.unconsumed_count == 1


@pytest.mark.parametrize("change", ["blocker", "exception", "version", "destination",
                                     "unsafe", "oversize", "schema", "missing_version"])
async def test_block_before_execution(capsule, change, monkeypatch):
    if change == "blocker":
        capsule.replay_blockers.append("secret")
    elif change == "exception":
        capsule.dependencies[0].exception_type = "ConnectError"
    elif change == "version":
        capsule.app_version = "other"
    elif change == "destination":
        capsule.dependencies[0].host = "example.test"
    elif change == "unsafe":
        capsule.request_body.data["password"] = "secret"
    store.save(capsule)
    path = store.directory / f"{capsule.request_id}.json"
    if change == "oversize":
        path.write_bytes(b" " * 300000)
    elif change == "missing_version":
        data = capsule.model_dump(mode="json")
        del data["schema_version"]
        path.write_text(json.dumps(data))
    elif change == "schema":
        path.write_text(capsule.model_dump_json().replace('"1.0"', '"9.0"'))
    monkeypatch.setattr(order_service, "create_app", lambda _: pytest.fail("Executed"))
    async with local(app) as client:
        response = await client.post(f"/replay/{capsule.request_id}")
    assert response.status_code == 200
    assert response.json()["outcome"] == "blocked"
    assert "secret" not in response.text


@pytest.mark.parametrize("mode", ["timeout", "error", "cancel"])
async def test_cleanup(capsule, monkeypatch, mode):
    async def fail(self, request):
        assert get_context() is None
        if mode == "cancel":
            raise asyncio.CancelledError
        if mode == "timeout":
            await asyncio.sleep(3)
        raise RuntimeError("private")

    monkeypatch.setattr(RecordedTransport, "respond", fail)
    monkeypatch.setattr(engine, "DEADLINE_SECONDS", 0.5)
    parent = RequestContext("outer")
    token = request_context.set(parent)
    try:
        if mode == "cancel":
            with pytest.raises(asyncio.CancelledError):
                await engine.replay(capsule.request_id, store)
        else:
            result = await engine.replay(capsule.request_id, store)
            assert result.outcome == "execution_error"
            assert result.exception_type == ("TimeoutError" if mode == "timeout" else "RuntimeError")
            assert result.actual_status is None
            assert "private" not in result.model_dump_json()
        assert get_context() is parent
    finally:
        request_context.reset(token)


async def test_same_status_different_error_body(capsule, monkeypatch):
    from fastapi import HTTPException, Request

    checkout = order_service.checkout

    async def changed_checkout(order: order_service.OrderRequest, request: Request):
        try:
            return await checkout(order, request)
        except HTTPException as error:
            error.detail = "Different failure"
            raise

    monkeypatch.setattr(order_service, "checkout", changed_checkout)
    result = await engine.replay(capsule.request_id, store)
    assert result.matched_statuses == [503]
    assert result.actual_status == result.original_status == 500
    assert result.actual_body.limitations
    assert result.outcome == "not_reproduced"
