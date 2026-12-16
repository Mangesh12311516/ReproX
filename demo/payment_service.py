
import asyncio

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

app = FastAPI(title="Demo Payment Service")

class PaymentRequest(BaseModel):
    order_id: str
    amount: int = Field(gt=0)

@app.get("/health")
def health_check():
    return {"status": "healthy"}

@app.post("/pay")
async def process_payment(payment: PaymentRequest):

    if payment.amount > 5000:
        raise HTTPException(
            status_code=503,
            detail="Payment gateway unavailable"
        )

    await asyncio.sleep(0.2)

    return {
        "order_id": payment.order_id,
        "amount": payment.amount,
        "payment_status": "success"
    }