"""Loopback-only synthetic capture and dashboard incident metadata."""
import asyncio
from ipaddress import ip_address
from uuid import UUID

import httpx
from fastapi import APIRouter, HTTPException, Request

from demo import order_service, payment_service
from engine.replay import unsupported
from sdk.capsule import IncidentSummary
from sdk.middleware import CaptureMiddleware
from storage.local import store

router = APIRouter()


class DashboardIncident(IncidentSummary):
    replay_blocker: str | None


def describe(summary: IncidentSummary) -> DashboardIncident:
    try:
        blocker = unsupported(store.get(summary.request_id), order_service.app.version)
    except (ValueError, FileNotFoundError, RecursionError):
        blocker = "Invalid or missing capsule"
    return DashboardIncident(**summary.model_dump(), replay_blocker=blocker)


@router.post("/demo/incident", status_code=201)
async def demo_incident(request: Request) -> DashboardIncident:
    try:
        local = request.client and ip_address(request.client.host).is_loopback
    except ValueError:
        local = False
    if not local or request.headers.get("sec-fetch-site") == "cross-site":
        raise HTTPException(403, "Local demo only")

    app = order_service.create_app(httpx.ASGITransport(app=payment_service.app))
    app.add_middleware(CaptureMiddleware, service_name="order-service",
                       app_version=app.version, storage=store)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                 base_url="http://demo.test", trust_env=False) as client:
        response = await client.post("/checkout", json={
            "order_id": "DEMO-7500", "product": "Festive Smartphone", "amount": 7500,
        })
    if response.status_code != 500:
        raise HTTPException(502, "Checkout did not produce the expected demo failure")
    try:
        identifier = UUID(response.headers["x-request-id"])
        capsule = await asyncio.to_thread(store.get, identifier)
    except (OSError, KeyError, ValueError):
        raise HTTPException(503, "Demo capture could not be read from incident storage") from None
    return DashboardIncident(**capsule.summary.model_dump(),
                             replay_blocker=unsupported(capsule, app.version))
