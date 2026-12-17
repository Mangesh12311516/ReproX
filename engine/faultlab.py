"""Controlled payment scenarios for the bundled, single-payment checkout."""

import asyncio
from collections import Counter
from json import JSONDecodeError
from time import perf_counter
from uuid import UUID

import httpx
from starlette.datastructures import Headers

from demo import fixed_order_service, order_service
from sdk.context import request_context
from sdk.middleware import BodyObserver
from storage.base import IncidentStore
from storage.experiments import experiments

from .experiment import FaultConfig, FaultExperimentResult, LatencyConfig, Scenario, SuiteResult
from .mock_transport import RecordedTransport, ReplayMismatch
from .replay import unsupported

DEADLINE_SECONDS = 5
SUITE_DELAY_MS = 250
BASELINE = order_service.app.version
CANDIDATE = fixed_order_service.VERSION
FACTORIES = {BASELINE: order_service.create_app, CANDIDATE: fixed_order_service.create_app}


class FaultTransport(RecordedTransport):
    def __init__(self, calls, result):
        self.result = result
        super().__init__(calls)

    async def respond(self, request):
        result = self.result
        result.dependency_calls += 1
        call = self.match(request)
        config = result.config
        if isinstance(config, LatencyConfig):
            await asyncio.sleep(config.delay_ms / 1000)

        if config.fault_type == "timeout":
            result.injected = FaultConfig(fault_type='timeout')
            result.dependency_exception = 'ReadTimeout'
            raise httpx.ReadTimeout("Synthetic payment timeout", request=request)
        if config.fault_type == "http_error":
            result.injected = FaultConfig(fault_type='http_error')
            response = httpx.Response(503, json={"detail": "Payment gateway unavailable"})
        elif config.fault_type == "malformed_response":
            result.injected = FaultConfig(fault_type='malformed_response')
            response = httpx.Response(200, content=b'{"payment_status":',
                                      headers={"Content-Type": "application/json"})
        else:
            result.injected = config.model_copy()
            response = httpx.Response(200, json={**call.request_body.data,
                                                 "payment_status": "success"})
        result.dependency_status = response.status_code
        self.matched_statuses.append(response.status_code)
        return response


async def execute(capsule, result):
    transport = FaultTransport(capsule.dependencies, result)
    app = FACTORIES[result.app_version](transport)
    if app.version != result.app_version:
        raise ValueError("Unexpected registered application version")

    async def observe(scope, receive, send):
        # FastAPI can emit a response and then re-raise the original exception.
        body = BodyObserver("/checkout", "response")
        media_type = ""

        async def observe_send(message):
            nonlocal media_type
            await send(message)
            if message["type"] == "http.response.start":
                result.actual_status = message["status"]
                media_type = Headers(scope=message).get("content-type", "")
            elif message["type"] == "http.response.body":
                body.observe(message, media_type, message.get("more_body", False))
                result.actual_body = body.body

        try:
            await app(scope, receive, observe_send)
        except ReplayMismatch:
            raise
        except Exception as exc:
            result.exception_type = type(exc).__name__
            raise

    token = request_context.set(None)
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=observe),
                                     base_url="http://fault.test", trust_env=False) as client:
            await client.post("/checkout", json=capsule.request_body.data)
    except ReplayMismatch:
        result.outcome = "dependency_mismatch"
        result.diagnostics.extend(transport.errors)
        return
    except (httpx.ReadTimeout, JSONDecodeError) as exc:
        expected = (isinstance(exc, httpx.ReadTimeout) and result.dependency_exception
                    or isinstance(exc, JSONDecodeError)
                    and result.config.fault_type == "malformed_response"
                    and result.dependency_status == 200)
        if not expected:
            raise
        result.diagnostics.append("Checkout propagated the injected payment failure")
    finally:
        request_context.reset(token)

    if result.dependency_calls != 1 or transport.errors:
        result.outcome = "dependency_mismatch"
        result.diagnostics.append("Expected exactly one matching payment call")
    else:
        result.outcome = "completed"


async def experiment(capsule_id: UUID, config: Scenario, storage: IncidentStore):
    started = perf_counter()
    result = FaultExperimentResult(capsule_id=capsule_id, config=config,
                                   app_version=order_service.app.version)
    capsule = None
    try:
        async with asyncio.timeout(DEADLINE_SECONDS):
            try:
                capsule = await asyncio.to_thread(storage.get, capsule_id)
                reason = unsupported(capsule, result.app_version)
                if capsule.request_id != capsule_id or len(capsule.dependencies) != 1:
                    reason = "Expected a matching capsule with one payment recording"
            except (ValueError, RecursionError):
                reason = "Invalid or oversized capsule"
            if reason:
                result.diagnostics.append(reason)
            else:
                await execute(capsule, result)
    except TimeoutError:
        result.outcome = "deadline_exceeded"
        result.diagnostics.append("Experiment runner deadline exceeded")
    except Exception as exc:
        if isinstance(exc, FileNotFoundError) and capsule is None:
            raise
        result.outcome = "execution_error"
        result.diagnostics.append("Unable to load capsule or execute checkout")

    result.duration_ms = round((perf_counter() - started) * 1000, 3)
    try:
        await asyncio.to_thread(experiments.save, result)
        result.persisted = True
    except Exception:
        result.diagnostics.append("Experiment history write failed")
    return result


def scenarios():
    return [
        FaultConfig(fault_type="normal"),
        LatencyConfig(fault_type="latency", delay_ms=SUITE_DELAY_MS),
        FaultConfig(fault_type="timeout"),
        FaultConfig(fault_type="http_error"),
        FaultConfig(fault_type="malformed_response"),
    ]


async def suite(capsule_id: UUID, storage: IncidentStore) -> SuiteResult:
    results = [await experiment(capsule_id, config, storage) for config in scenarios()]
    return SuiteResult(
        results=results,
        outcomes=Counter(r.outcome for r in results),
        observed_statuses=Counter(str(r.actual_status) for r in results if r.actual_status is not None),
        persisted_count=sum(r.persisted for r in results),
    )
