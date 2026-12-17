"""Verification-only checkout. A mock payment transport is mandatory."""

from typing import Literal

import httpx
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict

from .order_service import OrderRequest, PAYMENT_URL, health_check

VERSION = "0.2.0"
INVALID = "Invalid payment gateway response"


class PaymentSuccess(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    order_id: str
    amount: int
    payment_status: Literal["success"]


def create_app(payment_transport: httpx.MockTransport) -> FastAPI:
    if not isinstance(payment_transport, httpx.MockTransport):
        raise TypeError("A mock payment transport is required")
    service = FastAPI(title="Demo Order Service", version=VERSION)
    service.get("/health")(health_check)

    @service.post("/checkout")
    async def checkout(order: OrderRequest):
        payment_request = {"order_id": order.order_id, "amount": order.amount}
        try:
            async with httpx.AsyncClient(transport=payment_transport, trust_env=False,
                                         timeout=3.0) as client:
                response = await client.post(PAYMENT_URL, json=payment_request)
        except httpx.TimeoutException:
            raise HTTPException(504, "Payment gateway timed out") from None
        except httpx.ConnectError:
            raise HTTPException(503, "Payment gateway unavailable") from None
        except httpx.RequestError:
            raise HTTPException(502, INVALID) from None

        if response.status_code == 503:
            raise HTTPException(503, "Payment gateway unavailable")
        if response.status_code != 200:
            raise HTTPException(502, INVALID)
        try:
            payment = PaymentSuccess.model_validate_json(response.content)
        except ValueError:
            raise HTTPException(502, INVALID) from None
        if payment.order_id != order.order_id or payment.amount != order.amount:
            raise HTTPException(502, INVALID)

        return {**order.model_dump(), "order_status": "confirmed", "payment": payment.model_dump()}

    return service
