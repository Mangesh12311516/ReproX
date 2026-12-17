"""Request-local metadata for synthetic HTTP traffic."""

from contextvars import ContextVar
from dataclasses import dataclass, field


@dataclass
class RequestContext:
    request_id: str
    dependencies: list[dict] = field(default_factory=list)
    call_count: int = 0


request_context: ContextVar[RequestContext | None] = ContextVar(
    "reprox_request", default=None
)


def get_context() -> RequestContext | None:
    return request_context.get()


def append_dependency(record: dict) -> None:
    context = get_context()
    if context is not None:
        context.dependencies.append(record)
