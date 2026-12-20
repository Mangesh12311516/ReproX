"""Opt in only on synthetic demo apps."""

import asyncio
import json
from datetime import UTC, datetime
from time import perf_counter
from uuid import uuid4

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from storage.base import IncidentStore
from storage.cloud import S3Store
from storage.local import store

from .capsule import Dependency, FailureCapsule, blockers
from .context import RequestContext, request_context
from .sanitizer import LIMITS, capture_json, safe_path, unavailable


class BodyObserver:
    """Inspect a single complete ASGI message without draining the stream."""

    def __init__(self, path, direction):
        self.path = path
        self.direction = direction
        self.body = unavailable()
        self.pending = None
        self.done = False

    def observe(self, message, media_type, more):
        if self.done:
            return
        raw = message.get("body", b"")
        self.done = True
        if len(raw) > LIMITS.max_bytes:
            self.body = unavailable("body too large")
        elif self.pending is not None and (more or raw):
            self.body = unavailable("streaming body")
        elif more and self.direction == "request":
            # ASGITransport terminates a buffered request with an empty frame.
            self.pending = raw
            self.done = False
            return
        elif more:
            self.body = unavailable("streaming body")
        else:
            self.body = capture_json(self.pending or raw, media_type, self.path, self.direction)
        self.pending = None


def report(message):
    try:
        print("[REPROX]", message)
    except (OSError, ValueError):
        pass


class CaptureMiddleware:
    def __init__(self, app: ASGIApp, service_name: str, app_version: str = "unknown",
                 storage: IncidentStore = store, synthetic_demo: bool = False):
        self.app = app
        self.service_name = service_name
        self.app_version = app_version
        self.storage = storage
        self.synthetic_demo = synthetic_demo

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        context = RequestContext(str(uuid4()))
        timestamp = datetime.now(UTC)
        started = perf_counter()
        status = exception_type = None
        path = safe_path(scope["path"])
        method = scope["method"]
        if method not in ("GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"):
            method = "[omitted]"
        route = path if method == "POST" else "[omitted]"
        incoming = BodyObserver(route, "request")
        outgoing = BodyObserver(route, "response")
        response_type = ""

        async def capture_receive():
            message = await receive()
            if message["type"] == "http.request":
                incoming.observe(message, Headers(scope=scope).get("content-type", ""),
                                 message.get("more_body", False))
            return message

        async def capture_send(message: Message) -> None:
            nonlocal status, response_type
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = MutableHeaders(scope=message)
                headers["X-Request-ID"] = context.request_id
                response_type = headers.get("content-type", "")
            elif message["type"] == "http.response.body":
                outgoing.observe(message, response_type, message.get("more_body", False))
            await send(message)

        token = request_context.set(context)
        try:
            await self.app(scope, capture_receive, capture_send)
        except Exception as exc:
            exception_type = type(exc).__name__
            raise
        finally:
            request_context.reset(token)
            if exception_type or (status is not None and 500 <= status < 600):
                # An outer handler may generate a 500 after we re-raise.
                try:
                    calls = sorted((Dependency(**d) for d in context.dependencies),
                                   key=lambda call: call.sequence)
                    reasons = blockers(incoming.body, outgoing.body, calls, context)
                    if route != "/checkout" or exception_type:
                        reasons.append("Unsupported route or unhandled exception")
                    capsule = FailureCapsule(
                        request_id=context.request_id, timestamp=timestamp,
                        service=self.service_name, app_version=self.app_version,
                        method=method, path=path, observed_status=status,
                        exception_type=exception_type,
                        duration_ms=round((perf_counter() - started) * 1000, 3),
                        dependencies=calls, request_body=incoming.body,
                        response_body=outgoing.body, replay_blockers=reasons,
                    )
                    metadata = capsule.summary.model_dump(mode="json")
                    metadata["dependencies"] = [
                        call.model_dump(exclude={"request_body", "response_body", "sequence"})
                        for call in calls
                    ]
                    # Only the fixed, server-generated dashboard checkout can leave the machine.
                    if isinstance(self.storage, S3Store) and not self.synthetic_demo:
                        raise PermissionError("S3 capture requires the synthetic demo")
                    await asyncio.to_thread(self.storage.save, capsule)
                    report("Incident captured: " + json.dumps(metadata))
                except Exception:
                    report("Incident capture or storage failed")
