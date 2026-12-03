"""Checkout domain service calculating totals and persisting orders."""

from __future__ import annotations

from sqlalchemy.orm import Session

from shop.models import Order


class CheckoutError(ValueError):
    """Domain validation error during checkout."""


class CheckoutService:
    """Processes cart items into persisted customer orders."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def place_order(
        self,
        *,
        customer_email: str,
        subtotal: float,
        shipping_fee: float = 10.0,
    ) -> Order:
        if subtotal <= 0:
            raise CheckoutError("Order subtotal must be positive.")

        final_total = round(subtotal + shipping_fee, 2)
        order = Order(
            customer_email=customer_email,
            subtotal=round(subtotal, 2),
            discount_amount=0.0,
            shipping_fee=round(shipping_fee, 2),
            final_total=final_total,
        )
        self.session.add(order)
        self.session.commit()
        self.session.refresh(order)
        return order
