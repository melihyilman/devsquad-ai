# Demo E-Commerce Application (DevSquad AI Target Fixture)

A clean, self-contained **Python/FastAPI + SQLAlchemy + React/TypeScript** e-commerce checkout application designed as a reproducible target repository for **DevSquad AI** (Section 3 canonical scenario).

## Existing Architecture

- `backend/shop/database.py`: SQLite/SQLAlchemy 2.0 session & declarative base.
- `backend/shop/models.py`: `Order` persistence entity.
- `backend/shop/services/checkout_service.py`: `CheckoutService.place_order(...)` calculating subtotal, flat shipping, and persisting orders.
- `backend/shop/api/checkout.py`: FastAPI `POST /checkout/orders` and `GET /checkout/orders/{order_id}`.
- `frontend/src/CheckoutPage.tsx`: React/TypeScript checkout form submitting items and displaying order summary.
- `tests/test_checkout.py`: Baseline `pytest` suite verifying standard checkout behavior.
