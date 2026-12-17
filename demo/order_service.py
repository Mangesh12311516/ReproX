
import httpx

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from sdk.http_client import captured_post
from sdk.middleware import CaptureMiddleware

app = FastAPI(title="Demo Order Service")
app.add_middleware(CaptureMiddleware, service_name="order-service", app_version=app.version)

PAYMENT_URL = "http://127.0.0.1:8002/pay"

class OrderRequest(BaseModel):
    order_id: str
    product: str
    amount: int = Field(gt=0)

@app.get("/health")
def health_check():
    return {"status": "healthy"}

@app.post("/checkout")
async def checkout(order: OrderRequest):

    async with httpx.AsyncClient(timeout=3.0) as client:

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
