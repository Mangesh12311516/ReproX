"""Guard the local API before request bodies or route handlers are evaluated."""

from ipaddress import ip_address
import re

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send


def permitted(scope: Scope) -> bool:
    client = scope.get("client")
    if not client:
        return False
    try:
        if not ip_address(client[0]).is_loopback:
            return False
    except ValueError:
        return False

    headers = Headers(scope=scope)
    sites = headers.getlist("sec-fetch-site")
    origins = headers.getlist("origin")
    if len(sites) > 1 or len(origins) > 1:
        return False
    if sites and sites[0].lower() not in {"same-origin", "none"}:
        return False
    if not origins and not sites:
        # Local command-line clients generally omit browser metadata.
        return True

    # Vite preserves the browser-facing Host, including its port.
    hosts = headers.getlist("host")
    if len(hosts) != 1:
        return False
    host = hosts[0].lower()
    if not re.fullmatch(r"(localhost|127[.]0[.]0[.]1|\[::1\])(:[0-9]{1,5})?", host):
        return False
    return not origins or origins[0].lower() == f"{scope['scheme']}://{host}"


class LocalAccess:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] == "http" and not permitted(scope):
            response = JSONResponse({"detail": "Local same-origin access only"}, status_code=403)
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)
