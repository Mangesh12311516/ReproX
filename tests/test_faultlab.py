import asyncio
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio

from backend.main import app
from demo import order_service, payment_service
from engine import faultlab
from engine.experiment import LatencyConfig
from sdk.context import get_context
from sdk.middleware import CaptureMiddleware
from storage.experiments import experiments
from storage.local import store

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def lab(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "directory", tmp_path / "incidents")
    monkeypatch.setattr(experiments, "directory", tmp_path / "experiments")
    monkeypatch.setattr(faultlab, "SUITE_DELAY_MS", 10)

    async def deny(*args, **kwargs):
        pytest.fail("Attempted a live network call")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", deny)
    capture = order_service.create_app(httpx.ASGITransport(app=payment_service.app))
    capture.add_middleware(CaptureMiddleware, service_name="order-service",
                           app_version=capture.version)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=capture),
                                 base_url="http://test") as client:
        response = await client.post("/checkout", json={
            "order_id": "ORD-1", "product": "Gift", "amount": 7500,
        })
        assert response.status_code == 500
    identifier = response.headers["x-request-id"]
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                 base_url="http://test") as client:
        yield client, identifier


async def test_suite_and_history(lab):
    client, identifier = lab
    path = store.directory / f"{identifier}.json"
    original = path.read_bytes()
    assert (await client.get("/openapi.json")).status_code == 200
    response = await client.post(f"/faults/{identifier}/suite")
    assert response.status_code == 200
    data = response.json()
    assert data["outcomes"] == {"completed": 5}
    assert data["observed_statuses"] == {"200": 2, "500": 3}
    assert data["persisted_count"] == 5
    normal, latency, timeout, error, malformed = data["results"]
    assert [r["config"]["fault_type"] for r in data["results"]] == [
        "normal", "latency", "timeout", "http_error", "malformed_response"]
    assert all(r["dependency_calls"] == 1 for r in data["results"])
    assert normal["actual_status"] == latency["actual_status"] == 200
    assert normal["actual_body"]["data"]["payment"] == {
        "order_id": "ORD-1", "amount": 7500, "payment_status": "success"}
    assert timeout["dependency_exception"] == timeout["exception_type"] == "ReadTimeout"
    assert timeout["dependency_status"] is None
    assert timeout["actual_status"] == malformed["actual_status"] == 500
    assert timeout["actual_body"]["limitations"] == ["unsupported media type"]
    assert error["dependency_status"] == 503
    assert error["actual_body"]["data"] == {"detail": "Checkout failed due to payment error"}
    assert malformed["dependency_status"] == 200
    assert malformed["exception_type"] == "JSONDecodeError"
    assert len((await client.get("/experiments?limit=2")).json()) == 2
    for record in data["results"]:
        assert (await client.get("/experiments/" + record["experiment_id"])).json() == record
    assert list(store.directory.iterdir()) == [path] and path.read_bytes() == original
    assert (await client.post(f"/replay/{identifier}")).json()["outcome"] == "reproduced"


async def test_latency_and_concurrency(lab, monkeypatch):
    client, identifier = lab
    entered = asyncio.Event()
    finished = asyncio.Event()
    original = faultlab.FaultTransport.respond

    async def signal(self, request):
        if self.result.config.fault_type == "latency":
            entered.set()
            response = await original(self, request)
            finished.set()
            return response
        return await original(self, request)

    monkeypatch.setattr(faultlab.FaultTransport, "respond", signal)
    url = f"/faults/{identifier}"
    slow = asyncio.create_task(client.post(url, json={"fault_type": "latency", "delay_ms": 80}))
    await asyncio.wait_for(entered.wait(), 3)
    assert not finished.is_set()
    fast, repeated = await asyncio.gather(
        client.post(url, json={"fault_type": "normal"}),
        client.post(url, json={"fault_type": "normal"}))
    results = [(await slow).json(), fast.json(), repeated.json()]
    assert results[0]["duration_ms"] >= 75
    assert len({r["experiment_id"] for r in results}) == 3
    assert all(r["dependency_calls"] == 1 and r["actual_status"] == 200 for r in results)


async def test_invalid_inputs(lab):
    client, identifier = lab
    for config in [
        {}, {"fault_type": "other"}, {"fault_type": "normal", "delay_ms": 0},
        {"fault_type": "timeout", "url": "https://example.test"},
        {"fault_type": "latency"},
        *[{"fault_type": "latency", "delay_ms": delay} for delay in (-1, 2501, True, "5", 1.5)],
    ]:
        assert (await client.post(f"/faults/{identifier}", json=config)).status_code == 422
    for key, code in [("bad", 422), (str(uuid4()), 404)]:
        assert (await client.get(f"/experiments/{key}")).status_code == code
        assert (await client.post(f"/faults/{key}/suite")).status_code == code
        result = await client.post(f"/faults/{key}", json={"fault_type": "normal"})
        assert result.status_code == code
    assert (await client.get("/experiments?limit=101")).status_code == 422
    assert not experiments.directory.exists()


async def test_blocked_and_mismatch(lab):
    client, identifier = lab
    capsule = store.get(identifier)
    capsule.dependencies[0].request_body.data["amount"] = 1
    for outcome in ("dependency_mismatch", "blocked"):
        store.save(capsule)
        result = (await client.post(f"/faults/{identifier}", json={"fault_type": "timeout"})).json()
        assert result["outcome"] == outcome
        assert result["dependency_exception"] is result["dependency_status"] is None
        assert result["dependency_calls"] == (1 if outcome == "dependency_mismatch" else 0)
        capsule.replay_blockers.append("incomplete")


async def test_storage_failure(lab, monkeypatch):
    client, identifier = lab

    def broken(result):
        raise OSError("private")

    monkeypatch.setattr(experiments, "save", broken)
    response = await client.post(f"/faults/{identifier}", json={"fault_type": "http_error"})
    data = response.json()
    assert data["actual_status"] == 500 and data["outcome"] == "completed"
    assert not data["persisted"] and data["diagnostics"] and "private" not in response.text


async def test_deadline_and_cancellation(lab, monkeypatch):
    _, identifier = lab
    entered = asyncio.Event()

    async def stall(self, request):
        entered.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(faultlab.FaultTransport, "respond", stall)
    config = LatencyConfig(fault_type="latency", delay_ms=0)
    task = asyncio.create_task(faultlab.experiment(store.get(identifier).request_id, config, store))
    await asyncio.wait_for(entered.wait(), 3)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not experiments.directory.exists()
    monkeypatch.setattr(faultlab, "DEADLINE_SECONDS", 0.1)
    result = await faultlab.experiment(store.get(identifier).request_id, config, store)
    assert result.outcome == "deadline_exceeded"
    assert result.dependency_exception is result.actual_status is None
    assert get_context() is None


async def test_oversized_history_file(lab):
    client, _ = lab
    experiments.directory.mkdir()
    key = uuid4()
    (experiments.directory / f"{key}.json").write_bytes(b" " * 262145)
    assert (await client.get(f"/experiments/{key}")).status_code == 404
    assert (await client.get("/experiments")).json() == []
