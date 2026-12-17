"""Execute only the bundled checkout app against in-process payment recordings."""

import asyncio
import json
from datetime import UTC, datetime
from time import perf_counter
from typing import Literal
from uuid import UUID, uuid4

import httpx
from pydantic import BaseModel, Field

from demo import order_service
from sdk.capsule import FailureCapsule
from sdk.context import request_context
from sdk.sanitizer import Body, capture_json
from storage.base import IncidentStore

from .mock_transport import PAYMENT, RecordedTransport, ReplayMismatch

DEADLINE_SECONDS = 5


class ReplayResult(BaseModel):
    run_id: UUID = Field(default_factory=uuid4)
    request_id: UUID
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    app_version: str
    original_status: int | None = None
    actual_status: int | None = None
    original_body: Body | None = None
    actual_body: Body | None = None
    duration_ms: float = 0
    recorded_count: int = 0
    matched_count: int = 0
    matched_statuses: list[int] = []
    unconsumed_count: int = 0
    outcome: Literal["blocked", "reproduced", "not_reproduced", "replay_mismatch",
                     "execution_error"] = "blocked"
    diagnostics: list[str] = []
    exception_type: str | None = None


def complete(body: Body, path: str, direction: str) -> bool:
    raw = json.dumps(body.data).encode()
    checked = capture_json(raw, "application/json", path, direction)
    return not body.limitations and not checked.limitations and checked.data == body.data


def unsupported(c: FailureCapsule, version: str) -> str | None:
    if ("schema_version" not in c.model_fields_set or c.schema_version != "1.0" or c.privacy_policy != "synthetic-demo-v1"
            or c.service != "order-service" or c.app_version != version):
        return "Unsupported schema, service or application version"
    if c.method != "POST" or c.path != "/checkout":
        return "Only POST /checkout is supported"
    if c.exception_type is not None or any(d.exception_type is not None for d in c.dependencies):
        return "Exception recordings cannot be replayed"
    if c.replay_blockers:
        return "Capture reported replay blockers"
    if (c.observed_status is None or not 500 <= c.observed_status < 600
            or not complete(c.request_body, "/checkout", "request")
            or not complete(c.response_body, "/checkout", "response")
            or set(c.response_body.data) != {"detail"}):
        return "Expected a complete checkout request and observed JSON failure"
    if not 1 <= len(c.dependencies) <= 16:
        return "Expected 1 to 16 payment recordings"
    for index, call in enumerate(c.dependencies, 1):
        if (call.sequence != index or call.method != "POST"
                or (call.host, call.port, call.path) != (PAYMENT.host, PAYMENT.port, PAYMENT.path)):
            return "Unsupported dependency sequence or destination"
        if (call.status not in (200, 503)
                or not complete(call.request_body, "/pay", "request")
                or not complete(call.response_body, "/pay", "response")):
            return "Incomplete or unsupported payment recording"
        keys = {"detail"} if call.status == 503 else {"order_id", "amount", "payment_status"}
        if set(call.response_body.data) != keys:
            return "Payment body does not match recorded status"
    return None


async def execute(capsule: FailureCapsule, result: ReplayResult):
    transport = RecordedTransport(capsule.dependencies)
    app = order_service.create_app(transport)
    token = request_context.set(None)
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://replay.test", trust_env=False) as client:
            response = await client.post("/checkout", json=capsule.request_body.data)
        result.actual_status = response.status_code
        result.actual_body = capture_json(response.content, response.headers.get("content-type", ""),
                                          "/checkout", "response")
    except ReplayMismatch:
        # The transport records safe diagnostics before refusing a call.
        pass
    finally:
        request_context.reset(token)
        result.matched_statuses = transport.matched_statuses
        result.matched_count = len(transport.matched_statuses)
        result.unconsumed_count = transport.remaining
        result.diagnostics.extend(transport.errors)
        if transport.remaining:
            result.diagnostics.append("Unconsumed payment recordings")

    if result.diagnostics:
        result.outcome = "replay_mismatch"
    elif result.actual_status == result.original_status and result.actual_body == result.original_body:
        result.outcome = "reproduced"
    else:
        result.outcome = "not_reproduced"
        result.diagnostics.append("Checkout status or sanitized response body differed")


async def replay(capsule_id: UUID, storage: IncidentStore) -> ReplayResult:
    started = perf_counter()
    result = ReplayResult(request_id=capsule_id, app_version=order_service.app.version)
    try:
        async with asyncio.timeout(DEADLINE_SECONDS):
            try:
                capsule = await asyncio.to_thread(storage.get, capsule_id)
                if capsule.request_id != capsule_id:
                    raise ValueError("Wrong recording")
                result.recorded_count = result.unconsumed_count = len(capsule.dependencies)
                result.original_status = capsule.observed_status
                reason = unsupported(capsule, result.app_version)
            except (ValueError, RecursionError):
                result.diagnostics.append("Invalid, oversized or unsupported capsule")
                return result
            if reason:
                result.diagnostics.append(reason)
                return result
            result.original_body = capsule.response_body
            await execute(capsule, result)
    except FileNotFoundError:
        if result.original_body is None:
            raise
        result.outcome = "execution_error"
        result.exception_type = "FileNotFoundError"
        result.diagnostics.append("Application execution failed")
    except Exception as exc:
        result.outcome = "execution_error"
        result.exception_type = type(exc).__name__
        result.diagnostics.append("Replay deadline exceeded" if isinstance(exc, TimeoutError)
                                  else "Storage or application execution failed")
    finally:
        result.duration_ms = round((perf_counter() - started) * 1000, 3)
    return result
