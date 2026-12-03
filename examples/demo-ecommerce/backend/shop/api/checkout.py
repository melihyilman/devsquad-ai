"""FastAPI routes for demo-ecommerce checkout."""

from __future__ import annotations

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from shop.database import create_shop_session_factory
from shop.services.checkout_service import CheckoutError, CheckoutService


class PlaceOrderRequest(BaseModel):
    customer_email: str
    subtotal: float = Field(gt=0)
    shipping_fee: float = Field(default=10.0, ge=0)


class OrderResponse(BaseModel):
    id: int
    customer_email: str
    subtotal: float
    discount_amount: float
    shipping_fee: float
    final_total: float
    applied_coupon_code: str | None = None


def create_shop_app(db_url: str = "sqlite:///./shop_demo.db") -> FastAPI:
    session_factory = create_shop_session_factory(db_url)
    app = FastAPI(title="Demo E-Commerce Checkout API")

    def get_db() -> Session:  # type: ignore[misc]
        with session_factory() as session:
            yield session

    @app.post("/checkout/orders", response_model=OrderResponse)
    def create_order(body: PlaceOrderRequest, db: Session = Depends(get_db)) -> OrderResponse:
        svc = CheckoutService(db)
        try:
            order = svc.place_order(
                customer_email=body.customer_email,
                subtotal=body.subtotal,
                shipping_fee=body.shipping_fee,
            )
        except CheckoutError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        return OrderResponse(
            id=order.id,
            customer_email=order.customer_email,
            subtotal=order.subtotal,
            discount_amount=order.discount_amount,
            shipping_fee=order.shipping_fee,
            final_total=order.final_total,
            applied_coupon_code=order.applied_coupon_code,
        )

    return app
