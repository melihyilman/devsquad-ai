import React, { useState } from "react";

export interface CheckoutFormProps {
  subtotal: number;
  shippingFee?: number;
  onOrderPlaced?: (orderId: number, finalTotal: number) => void;
}

export const CheckoutPage: React.FC<CheckoutFormProps> = ({
  subtotal,
  shippingFee = 10,
  onOrderPlaced,
}) => {
  const [email, setEmail] = useState("");
  const [statusMessage, setStatusMessage] = useState("");

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const res = await fetch("/checkout/orders", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        customer_email: email,
        subtotal,
        shipping_fee: shippingFee,
      }),
    });
    const data = await res.json();
    if (res.ok) {
      setStatusMessage(`Order #${data.id} confirmed: $${data.final_total}`);
      onOrderPlaced?.(data.id, data.final_total);
    } else {
      setStatusMessage(data.detail || "Checkout failed");
    }
  };

  return (
    <form onSubmit={handleSubmit} data-testid="checkout-form">
      <h2>Checkout Summary</h2>
      <p>Subtotal: ${subtotal.toFixed(2)}</p>
      <p>Shipping: ${shippingFee.toFixed(2)}</p>
      <input
        type="email"
        placeholder="Customer email"
        value={email}
        onChange={(e) => setEmail(e.target.value)}
        required
      />
      <button type="submit">Complete Purchase</button>
      {statusMessage && <div role="status">{statusMessage}</div>}
    </form>
  );
};
