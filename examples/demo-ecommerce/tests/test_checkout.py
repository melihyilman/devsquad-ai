"""Baseline checkout tests for demo-ecommerce."""

from fastapi.testclient import TestClient

from shop.api.checkout import create_shop_app


def test_standard_checkout_creates_order(tmp_path):
    app = create_shop_app(f"sqlite:///{tmp_path / 'shop.db'}")
    client = TestClient(app)
    resp = client.post(
        "/checkout/orders",
        json={"customer_email": "buyer@example.com", "subtotal": 120.0, "shipping_fee": 10.0},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["final_total"] == 130.0
    assert body["discount_amount"] == 0.0
