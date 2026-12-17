"""Opt in only on synthetic demo apps. Paths are logged verbatim."""

import json
from datetime import UTC, datetime
from time import perf_counter
from uuid import uuid4

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .context import RequestContext, request_context


class CaptureMiddleware:
    def __init__(self, app: ASGIApp, service_name: str):
        self.app = app
        self.service_name = service_name

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        context = RequestContext(str(uuid4()))
        timestamp = datetime.now(UTC).isoformat()
        started = perf_counter()
        status = None
        exception_type = None

        async def capture_send(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                MutableHeaders(scope=message)["X-Request-ID"] = context.request_id
            await send(message)

        token = request_context.set(context)
        try:
            await self.app(scope, receive, capture_send)
        except Exception as exc:
            exception_type = type(exc).__name__
            raise
        finally:
            request_context.reset(token)
            if exception_type or (status is not None and 500 <= status < 600):
                # An outer error handler may send a 500 after we re-raise.
                incident = {
                    "request_id": context.request_id,
                    "timestamp": timestamp,
                    "service": self.service_name,
                    "method": scope["method"],
                    "path": scope["path"],
                    "duration_ms": round((perf_counter() - started) * 1000, 3),
                    "observed_status": status,
                    "exception_type": exception_type,
                    "dependencies": context.dependencies,
                }
                try:
                    print("[REPROX] Incident captured:", json.dumps(incident))
                except (OSError, ValueError):
                    # A closed or unavailable stdout must not break checkout.
                    pass
