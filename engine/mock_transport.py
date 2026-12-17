"""Per-run, ordered payment recordings. No network transport is installed."""

import httpx

from sdk.capsule import Dependency
from sdk.sanitizer import capture_json

PAYMENT = httpx.URL("http://127.0.0.1:8002/pay")


class ReplayMismatch(Exception):
    pass


class RecordedTransport(httpx.MockTransport):
    def __init__(self, calls: list[Dependency]):
        self.calls = tuple(calls)
        self.matched_statuses = []
        self.errors = []
        super().__init__(self.respond)

    @property
    def remaining(self):
        return len(self.calls) - len(self.matched_statuses)

    def refuse(self, reason):
        self.errors.append(reason)
        raise ReplayMismatch(reason)

    def match(self, request: httpx.Request) -> Dependency:
        index = len(self.matched_statuses)
        if not self.remaining:
            self.refuse("Unexpected extra dependency call")
        call = self.calls[index]
        if (call.sequence != index + 1 or call.method != "POST"
                or request.method != call.method):
            self.refuse("Dependency sequence or method mismatch")
        if ((call.host, call.port, call.path) != (PAYMENT.host, PAYMENT.port, PAYMENT.path)
                or request.url != PAYMENT):
            self.refuse("Dependency destination or path mismatch")
        body = capture_json(request.content, request.headers.get("content-type", ""),
                            "/pay", "request")
        if body.limitations or body.data != call.request_body.data:
            self.refuse("Dependency request JSON mismatch")
        return call

    def respond(self, request: httpx.Request) -> httpx.Response:
        call = self.match(request)
        response = httpx.Response(call.status, json=call.response_body.data)
        self.matched_statuses.append(call.status)
        return response
