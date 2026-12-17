from uuid import uuid4

import httpx
import pytest
import pytest_asyncio


from backend.main import app
from demo import fixed_order_service, order_service, payment_service
from engine import faultlab
from sdk.middleware import CaptureMiddleware
from storage.experiments import experiments
from storage.local import store
from storage.verifications import verifications

pytestmark = pytest.mark.asyncio
ORDER = {"order_id": "ORD-27", "amount": 7000, "product": "Gift"}
PAYMENT = {"order_id": "ORD-27", "amount": 7000, "payment_status": "success"}


def local(application):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=application),
                             base_url="http://test", trust_env=False)


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    async def deny(*args, **kwargs):
        pytest.fail("Unexpected live HTTP call")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", deny)
    monkeypatch.setattr(store, "directory", tmp_path / "incidents")
    monkeypatch.setattr(experiments, "directory", tmp_path / "experiments")
    monkeypatch.setattr(verifications, "directory", tmp_path / "verifications")
    monkeypatch.setattr(faultlab, "SUITE_DELAY_MS", 5)


@pytest_asyncio.fixture
async def incident():
    capture = order_service.create_app(httpx.ASGITransport(app=payment_service.app))
    capture.add_middleware(CaptureMiddleware, service_name="order-service",
                           app_version=capture.version)
    async with local(capture) as client:
        response = await client.post("/checkout", json=ORDER)
        assert response.status_code == 500
    return response.headers["x-request-id"]


async def test_comparison_and_history(incident):
    path = store.directory / f"{incident}.json"
    original = path.read_bytes()
    async with local(app) as client:
        response = await client.post(f"/verify/{incident}")
        assert response.status_code == 200
        report = response.json()
        assert report["verdict"] == "verified" and report["persisted"]
        assert report["baseline_version"] != report["candidate_version"]
        assert report["baseline"]["passed"] == 2 and report["baseline"]["failed"] == 3
        assert report["candidate"]["passed"] == 5
        assert report["baseline"]["denominator"] == report["candidate"]["denominator"] == 5
        assert report["baseline"]["pass_rate_percent"] == 40
        assert report["candidate"]["pass_rate_percent"] == 100
        assert report["improvement_percentage_points"] == 60
        assert report["newly_passing"] == ["timeout", "http_error", "malformed_response"]
        assert report["regressions"] == []
        rows = report["scenarios"]
        assert [r["baseline"]["result"]["actual_status"] for r in rows] == [200, 200, 500, 500, 500]
        assert [r["candidate"]["result"]["actual_status"] for r in rows] == [200, 200, 504, 503, 502]
        assert rows[2]["baseline"]["result"]["exception_type"] == "ReadTimeout"
        assert rows[4]["baseline"]["result"]["exception_type"] == "JSONDecodeError"
        for row in rows:
            for side in ("baseline", "candidate"):
                result = row[side]["result"]
                assert result["config"] == result["injected"] == row["config"]
                assert result["app_version"] == report[side + "_version"]
                assert result["dependency_calls"] == 1
            assert row["candidate"]["result"]["exception_type"] is None
        assert rows[0]["candidate"]["result"]["actual_body"]["data"] == {
            **ORDER, "order_status": "confirmed", "payment": PAYMENT}
        for row, message in zip(rows[2:], ["Payment gateway timed out",
                                           "Payment gateway unavailable",
                                           "Invalid payment gateway response"]):
            assert row["candidate"]["result"]["actual_body"]["data"] == {"detail": message}
        key = report["verification_id"]
        assert (await client.get(f"/verifications/{key}")).json() == report
        summary, = (await client.get("/verifications?limit=1")).json()
        assert summary["verification_id"] == key and "scenarios" not in summary
        assert not experiments.directory.exists()
        replay = (await client.post(f"/replay/{incident}")).json()
        assert replay["outcome"] == "reproduced"
        fault = (await client.post(f"/faults/{incident}", json={"fault_type": "timeout"})).json()
        assert fault["exception_type"] == "ReadTimeout"
    assert list(store.directory.iterdir()) == [path] and path.read_bytes() == original


@pytest.mark.parametrize("payload", [
    {}, [], None, dict(PAYMENT, amount=7001), dict(PAYMENT, amount="7000"),
    dict(PAYMENT, order_id="other"), dict(PAYMENT, payment_status="failed"),
    dict(PAYMENT, extra="private"),
])
async def test_reject_invalid_success(payload):
    calls = []

    def pay(request):
        calls.append(request)
        return httpx.Response(200, json=payload)

    async with local(fixed_order_service.create_app(httpx.MockTransport(pay))) as client:
        response = await client.post("/checkout", json=ORDER)
    assert len(calls) == 1 and response.status_code == 502
    assert response.json() == {"detail": "Invalid payment gateway response"}


@pytest.mark.parametrize("failure,status", [(httpx.ConnectError, 503), (httpx.ConnectTimeout, 504),
                                            (httpx.ReadError, 502), (None, 502)])
async def test_upstream_failure(failure, status):
    def pay(request):
        if failure:
            raise failure("private", request=request)
        return httpx.Response(409, json=PAYMENT)

    async with local(fixed_order_service.create_app(httpx.MockTransport(pay))) as client:
        response = await client.post("/checkout", json=ORDER)
    assert response.status_code == status and set(response.json()) == {"detail"}
    assert "private" not in response.text


async def test_regressed_candidate(incident, monkeypatch):
    original = fixed_order_service.PaymentSuccess.model_dump

    def corrupt_confirmation(payment, **kwargs):
        return {**original(payment, **kwargs), "order_id": "other"}

    monkeypatch.setattr(fixed_order_service.PaymentSuccess, "model_dump", corrupt_confirmation)
    async with local(app) as client:
        report = (await client.post(f"/verify/{incident}")).json()
    assert report["verdict"] == "not_verified"
    assert report["regressions"] == ["normal", "latency"]
    assert report["candidate"]["pass_rate_percent"] == 60
    assert report["improvement_percentage_points"] == 20


@pytest.mark.parametrize("mode", ["missing", "error", "blocked"])
async def test_incomplete_evidence(incident, monkeypatch, mode):
    execute = faultlab.execute

    async def incomplete(capsule, result):
        if result.config.fault_type == "normal" and result.app_version == faultlab.BASELINE:
            if mode == "error":
                raise RuntimeError("private")
            if mode == "blocked":
                return
            await execute(capsule, result)
            result.injected = None
        else:
            await execute(capsule, result)

    monkeypatch.setattr(faultlab, "execute", incomplete)
    async with local(app) as client:
        report = (await client.post(f"/verify/{incident}")).json()
    assert report["candidate"]["passed"] == 5
    assert report["verdict"] == "inconclusive"
    assert report["baseline"]["execution_errors" if mode == "error" else "inconclusive"] == 1


async def test_history_failure(incident, monkeypatch):
    def broken(report):
        raise OSError("private")

    monkeypatch.setattr(verifications, "save", broken)
    async with local(app) as client:
        response = await client.post(f"/verify/{incident}")
    report = response.json()
    assert report["verdict"] == "verified" and not report["persisted"]
    assert report["diagnostics"] and "private" not in response.text


async def test_invalid_inputs_and_versions(incident):
    capsule = store.get(incident)
    capsule.app_version = faultlab.CANDIDATE
    store.save(capsule)
    async with local(app) as client:
        assert (await client.post(f"/verify/{incident}")).status_code == 409
        assert (await client.post(f"/replay/{incident}")).json()["outcome"] == "blocked"
        for key, code in [("bad", 422), (uuid4(), 404)]:
            assert (await client.post(f"/verify/{key}")).status_code == code
            assert (await client.get(f"/verifications/{key}")).status_code == code
        assert (await client.get("/verifications?limit=101")).status_code == 422
        verifications.directory.mkdir()
        key = uuid4()
        (verifications.directory / f"{key}.json").write_bytes(b" " * 262145)
        assert (await client.get(f"/verifications/{key}")).status_code == 404
        assert (await client.get("/verifications")).json() == []
