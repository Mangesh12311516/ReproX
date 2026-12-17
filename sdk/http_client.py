"""Observe only buffered HTTPX data. Never read a live stream for capture."""

from time import perf_counter
from typing import Any

import httpx

from .context import append_dependency, get_context
from .sanitizer import capture_json, safe_path, unavailable


async def captured_post(
    client: httpx.AsyncClient, url: str | httpx.URL, **kwargs: Any
) -> httpx.Response:
    context = get_context()
    if context is None:
        return await client.post(url, **kwargs)
    context.call_count += 1
    sequence = context.call_count
    if sequence > 16:
        return await client.post(url, **kwargs)

    response = None
    error = None
    request = None
    started = perf_counter()
    try:
        response = await client.post(url, **kwargs)
        # Inspect response metadata only inside the guarded capture block.
        return response
    except Exception as exc:
        error = type(exc).__name__
        if isinstance(exc, httpx.RequestError):
            try:
                request = exc.request
            except RuntimeError:
                pass
        raise
    finally:
        elapsed = round((perf_counter() - started) * 1000, 3)
        try:
            if response is not None:
                request = response.request
            target = request.url if request is not None else httpx.URL(url)
            known = target.host == "127.0.0.1" and target.scheme == "http" and target.port == 8002
            path = safe_path(target.path) if known else "[omitted]"
            sent = received = unavailable()
            if request is not None and path == "/pay":
                try:
                    sent = capture_json(request.content, request.headers.get("content-type", ""),
                                        path, "request")
                except httpx.RequestNotRead:
                    sent = unavailable("streaming request")
                if response is not None:
                    received = capture_json(response.content, response.headers.get("content-type", ""),
                                            path, "response")
            append_dependency({
                "sequence": sequence, "method": "POST", "path": path,
                "host": target.host if known else None,
                "port": target.port if known else None,
                "status": response.status_code if response is not None else None,
                "exception_type": error, "duration_ms": elapsed,
                "request_body": sent, "response_body": received,
            })
        except Exception:
            # Capture must never replace the client's return value or error.
            # A missing sequence number blocks replay.
            pass
