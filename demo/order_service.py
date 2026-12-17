
import httpx

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from sdk.http_client import captured_post
from sdk.middleware import CaptureMiddleware

PAYMENT_URL = "http://127.0.0.1:8002/pay"

class OrderRequest(BaseModel):
    order_id: str
    product: str
    amount: int = Field(gt=0)


def health_check():
    return {"status": "healthy"}


async def checkout(order: OrderRequest, request: Request):

    transport = request.app.state.payment_transport
    options = {} if transport is None else {"transport": transport, "trust_env": False}
    async with httpx.AsyncClient(timeout=3.0, **options) as client:

        response = await captured_post(
            client,
            PAYMENT_URL,
            json={
                "order_id": order.order_id,
                "amount": order.amount
            }
        )

        if response.status_code != 200:
            raise HTTPException(
                status_code=500,
                detail="Checkout failed due to payment error"
            )

        payment_result = response.json()

    return {
        "order_id": order.order_id,
        "product": order.product,
        "amount": order.amount,
        "order_status": "confirmed",
        "payment": payment_result
    }


def create_app(payment_transport: httpx.AsyncBaseTransport | None = None) -> FastAPI:
    service = FastAPI(title="Demo Order Service")
    service.state.payment_transport = payment_transport
    if payment_transport is None:
        service.add_middleware(CaptureMiddleware, service_name="order-service",
                               app_version=service.version)
    service.get("/health")(health_check)
    service.post("/checkout")(checkout)
    return service


app = create_app()
