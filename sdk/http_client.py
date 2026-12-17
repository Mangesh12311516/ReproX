"""Capture POST metadata while leaving transport selection to the caller."""

from time import perf_counter
from typing import Any

import httpx

from .context import append_dependency


async def captured_post(
    client: httpx.AsyncClient, url: str | httpx.URL, **kwargs: Any
) -> httpx.Response:
    target = httpx.URL(url)
    if target.is_relative_url:
        target = client.build_request("POST", url).url

    status = None
    exception_type = None
    started = perf_counter()
    try:
        response = await client.post(url, **kwargs)
        status = response.status_code
        return response
    except Exception as exc:
        exception_type = type(exc).__name__
        raise
    finally:
        append_dependency({
            "method": "POST",
            "host": target.host,
            "port": target.port or {"http": 80, "https": 443}.get(target.scheme),
            "path": target.path,
            "status": status,
            "exception_type": exception_type,
            "duration_ms": round((perf_counter() - started) * 1000, 3),
        })
