"""Full Section 3 E2E test: Percentage-based discount coupons on examples/demo-ecommerce with hidden acceptance verification."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.config import Settings
from app.domain.contracts import (
    ApiEndpointContract,
    BudgetConfig,
    BudgetLedger,
    CodeCitation,
    ImplementationReport,
    PullRequestDraft,
    RequirementsSpec,
    ReviewReport,
    TaskSpec,
    TechnicalDesign,
    TestReport,
)
from app.domain.enums import AgentRole, ApprovalStatus, RunStatus
from app.integrations.llm_factory import LLMFactory
from app.orchestration.graph import DevSquadOrchestrator
from app.persistence.db import DatabaseManager
from app.persistence.repositories import DevSquadRepository
from app.retrieval.service import CodeRetrievalService
from app.tools.catalog import build_tools_for_role
from app.tools.gateway import ToolGateway

SECTION_3_PROMPT = """Implement percentage-based discount coupons during checkout.
Validate coupon expiration dates, usage limits and minimum order values.
Persist coupon usage, expose the necessary API endpoints, update the React
checkout UI, and add automated tests. Follow the existing architecture."""


def build_coupon_demo_scripted_agent():
    """Scripted multi-agent collaborator exercising real Code RAG, file reads/writes, Backend + Frontend + QA, and DevOps."""

    async def _handler(role: AgentRole, state: dict[str, Any], gateway: ToolGateway) -> BaseModel:
        tools = {t.name: t for t in build_tools_for_role(gateway, role)}

        if role == AgentRole.PRODUCT_OWNER:
            await tools["list_files"].ainvoke({"directory": "."})
            await tools["read_file"].ainvoke({"path": "README.md"})
            return RequirementsSpec(
                summary="Percentage-based checkout discount coupons with expiration, usage limits, and min order value.",
                business_goal="Increase checkout conversion with controlled promotional coupons.",
                in_scope=[
                    "Persist Coupon and CouponRedemption entities in SQLAlchemy",
                    "Validate coupon expiration timestamp, max_uses limit, and min_order_value",
                    "Expose POST /checkout/coupons and coupon_code support in POST /checkout/orders",
                    "Update React CheckoutPage.tsx with coupon input and discount display",
                    "Add automated positive and negative checkout coupon tests",
                ],
                acceptance_criteria={
                    "AC1": "Valid percentage coupon discounts subtotal and increments times_used.",
                    "AC2": "Expired coupon returns HTTP 400.",
                    "AC3": "Exhausted usage limit coupon returns HTTP 400.",
                    "AC4": "Subtotal below min_order_value returns HTTP 400.",
                    "AC5": "React CheckoutPage.tsx supports entering and submitting coupon_code.",
                },
                tasks=[
                    TaskSpec(
                        task_id="task-backend-coupons",
                        title="Add Coupon persistence, CheckoutService validation, and FastAPI endpoints",
                        assigned_role="backend_dev",
                        target_paths=[
                            "backend/shop/models.py",
                            "backend/shop/services/checkout_service.py",
                            "backend/shop/api/checkout.py",
                        ],
                        acceptance_criteria_ids=["AC1", "AC2", "AC3", "AC4"],
                    ),
                    TaskSpec(
                        task_id="task-frontend-coupons",
                        title="Add coupon code field and discount feedback in CheckoutPage.tsx",
                        assigned_role="frontend_dev",
                        depends_on=["task-backend-coupons"],
                        target_paths=["frontend/src/CheckoutPage.tsx"],
                        acceptance_criteria_ids=["AC5"],
                    ),
                    TaskSpec(
                        task_id="task-qa-coupons",
                        title="Author positive and negative automated coupon checkout tests",
                        assigned_role="qa_engineer",
                        depends_on=["task-backend-coupons", "task-frontend-coupons"],
                        target_paths=["tests/test_checkout.py"],
                    ),
                ],
            )

        if role == AgentRole.ARCHITECT:
            # Multi-step Agentic RAG!
            await tools["search_code"].ainvoke({"query": "CheckoutService place_order subtotal"})
            await tools["find_symbol"].ainvoke({"symbol": "CheckoutPage"})
            await tools["read_file"].ainvoke({"path": "backend/shop/models.py"})
            await tools["read_file"].ainvoke({"path": "backend/shop/services/checkout_service.py"})
            await tools["read_file"].ainvoke({"path": "frontend/src/CheckoutPage.tsx"})
            return TechnicalDesign(
                architecture_summary=(
                    "Add Coupon and CouponUsage models in backend/shop/models.py, validate expiration, "
                    "max_uses, and min_order_value inside CheckoutService, expose POST /checkout/coupons "
                    "and optional coupon_code on POST /checkout/orders, and add couponCode state to CheckoutPage.tsx."
                ),
                citations=[
                    CodeCitation(
                        path="backend/shop/models.py",
                        line_start=11,
                        line_end=25,
                        revision_id=gateway.ctx.base_commit_sha,
                        symbol="Order",
                        rationale="Order table already reserves discount_amount and applied_coupon_code",
                    ),
                    CodeCitation(
                        path="backend/shop/services/checkout_service.py",
                        line_start=13,
                        line_end=37,
                        revision_id=gateway.ctx.base_commit_sha,
                        symbol="CheckoutService.place_order",
                        rationale="Order calculation and persistence entry point",
                    ),
                    CodeCitation(
                        path="frontend/src/CheckoutPage.tsx",
                        line_start=9,
                        line_end=45,
                        revision_id=gateway.ctx.base_commit_sha,
                        symbol="CheckoutPage",
                        rationale="React checkout UI component",
                    ),
                ],
                backend_needed=True,
                frontend_needed=True,
                migrations_needed=False,
                affected_files=[
                    "backend/shop/models.py",
                    "backend/shop/services/checkout_service.py",
                    "backend/shop/api/checkout.py",
                    "frontend/src/CheckoutPage.tsx",
                    "tests/test_checkout.py",
                ],
                api_contracts=[
                    ApiEndpointContract(
                        method="POST",
                        path="/checkout/coupons",
                        request_summary="Create coupon with code, discount_percent, expires_at, max_uses, min_order_value",
                        response_summary="Created coupon details",
                        status_codes=[201, 400],
                    ),
                    ApiEndpointContract(
                        method="POST",
                        path="/checkout/orders",
                        request_summary="Place order with optional coupon_code",
                        response_summary="Order with discount_amount and final_total",
                        status_codes=[200, 400],
                    ),
                ],
                data_model_changes=["Add Coupon and CouponUsage SQLAlchemy models"],
                implementation_steps=[
                    "Define Coupon & CouponUsage models",
                    "Extend CheckoutService with create_coupon and coupon validation in place_order",
                    "Expose /checkout/coupons and coupon_code field in /checkout/orders",
                    "Add coupon input and discount summary in CheckoutPage.tsx",
                ],
                test_strategy=[
                    "Test valid coupon percentage calculation and persisted usage count",
                    "Test expired coupon, exceeded usage limit, and minimum order value rejection",
                ],
            )

        if role == AgentRole.BACKEND_DEV:
            await tools["read_file"].ainvoke({"path": "backend/shop/models.py"})
            await tools["write_file"].ainvoke(
                {
                    "path": "backend/shop/models.py",
                    "content": '''"""Persistence models for demo-ecommerce."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import DateTime, Float, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from shop.database import Base


class Coupon(Base):
    """Percentage-based promotional coupon."""

    __tablename__ = "coupons"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    discount_percent: Mapped[float] = mapped_column(Float, nullable=False)
    min_order_value: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    max_uses: Mapped[int] = mapped_column(Integer, default=100, nullable=False)
    times_used: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class Order(Base):
    """Customer checkout order entity."""

    __tablename__ = "orders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    customer_email: Mapped[str] = mapped_column(String(200), nullable=False)
    subtotal: Mapped[float] = mapped_column(Float, nullable=False)
    discount_amount: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    shipping_fee: Mapped[float] = mapped_column(Float, default=10.0, nullable=False)
    final_total: Mapped[float] = mapped_column(Float, nullable=False)
    applied_coupon_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), nullable=False
    )


class CouponUsage(Base):
    """Audit record persisting each coupon redemption against an order."""

    __tablename__ = "coupon_usages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    coupon_id: Mapped[int] = mapped_column(Integer, ForeignKey("coupons.id"), nullable=False)
    order_id: Mapped[int] = mapped_column(Integer, ForeignKey("orders.id"), nullable=False)
    customer_email: Mapped[str] = mapped_column(String(200), nullable=False)
    discount_applied: Mapped[float] = mapped_column(Float, nullable=False)
    redeemed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), nullable=False
    )
''',
                }
            )

            await tools["read_file"].ainvoke({"path": "backend/shop/services/checkout_service.py"})
            await tools["write_file"].ainvoke(
                {
                    "path": "backend/shop/services/checkout_service.py",
                    "content": '''"""Checkout domain service calculating totals, validating coupons, and persisting orders."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from shop.models import Coupon, CouponUsage, Order


class CheckoutError(ValueError):
    """Domain validation error during checkout."""


class CheckoutService:
    """Processes cart items and promotional coupons into persisted customer orders."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def create_coupon(
        self,
        *,
        code: str,
        discount_percent: float,
        expires_at: datetime,
        max_uses: int = 100,
        min_order_value: float = 0.0,
    ) -> Coupon:
        normalized = code.strip().upper()
        if not normalized or not (0.0 < discount_percent <= 100.0):
            raise CheckoutError("Coupon discount_percent must be between 0 and 100.")
        if max_uses < 1:
            raise CheckoutError("Coupon max_uses must be at least 1.")
        if min_order_value < 0:
            raise CheckoutError("Coupon min_order_value cannot be negative.")
        exp_utc = expires_at if expires_at.tzinfo else expires_at.replace(tzinfo=UTC)
        coupon = Coupon(
            code=normalized,
            discount_percent=discount_percent,
            expires_at=exp_utc,
            max_uses=max_uses,
            min_order_value=min_order_value,
            times_used=0,
        )
        self.session.add(coupon)
        self.session.commit()
        self.session.refresh(coupon)
        return coupon

    def validate_coupon(self, code: str, subtotal: float) -> Coupon:
        normalized = code.strip().upper()
        coupon = self.session.execute(
            select(Coupon).where(Coupon.code == normalized)
        ).scalar_one_or_none()
        if coupon is None:
            raise CheckoutError(f"Coupon {normalized!r} not found.")

        exp_utc = (
            coupon.expires_at
            if coupon.expires_at.tzinfo
            else coupon.expires_at.replace(tzinfo=UTC)
        )
        if datetime.now(UTC) >= exp_utc:
            raise CheckoutError(f"Coupon {normalized!r} has expired.")
        if coupon.times_used >= coupon.max_uses:
            raise CheckoutError(f"Coupon {normalized!r} usage limit exceeded.")
        if subtotal < coupon.min_order_value:
            raise CheckoutError(
                f"Order subtotal ${subtotal:.2f} is below coupon minimum ${coupon.min_order_value:.2f}."
            )
        return coupon

    def place_order(
        self,
        *,
        customer_email: str,
        subtotal: float,
        shipping_fee: float = 10.0,
        coupon_code: str | None = None,
    ) -> Order:
        if subtotal <= 0:
            raise CheckoutError("Order subtotal must be positive.")

        discount_amount = 0.0
        applied_coupon: Coupon | None = None
        if coupon_code and coupon_code.strip():
            applied_coupon = self.validate_coupon(coupon_code, subtotal)
            discount_amount = round(subtotal * (applied_coupon.discount_percent / 100.0), 2)

        final_total = round(max(0.0, subtotal - discount_amount) + shipping_fee, 2)
        order = Order(
            customer_email=customer_email,
            subtotal=round(subtotal, 2),
            discount_amount=discount_amount,
            shipping_fee=round(shipping_fee, 2),
            final_total=final_total,
            applied_coupon_code=applied_coupon.code if applied_coupon else None,
        )
        self.session.add(order)
        self.session.flush()

        if applied_coupon is not None:
            applied_coupon.times_used += 1
            self.session.add(
                CouponUsage(
                    coupon_id=applied_coupon.id,
                    order_id=order.id,
                    customer_email=customer_email,
                    discount_applied=discount_amount,
                )
            )

        self.session.commit()
        self.session.refresh(order)
        return order
''',
                }
            )

            await tools["read_file"].ainvoke({"path": "backend/shop/api/checkout.py"})
            await tools["write_file"].ainvoke(
                {
                    "path": "backend/shop/api/checkout.py",
                    "content": '''"""FastAPI routes for demo-ecommerce checkout and percentage discount coupons."""

from __future__ import annotations

from datetime import datetime

from fastapi import Depends, FastAPI, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from shop.database import create_shop_session_factory
from shop.models import Coupon
from shop.services.checkout_service import CheckoutError, CheckoutService


class CreateCouponRequest(BaseModel):
    code: str = Field(min_length=2, max_length=64)
    discount_percent: float = Field(gt=0, le=100)
    expires_at: datetime
    max_uses: int = Field(default=100, ge=1)
    min_order_value: float = Field(default=0.0, ge=0)


class CouponResponse(BaseModel):
    id: int
    code: str
    discount_percent: float
    min_order_value: float
    max_uses: int
    times_used: int
    expires_at: datetime


class PlaceOrderRequest(BaseModel):
    customer_email: str
    subtotal: float = Field(gt=0)
    shipping_fee: float = Field(default=10.0, ge=0)
    coupon_code: str | None = None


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

    def get_db():  # type: ignore[no-untyped-def]
        with session_factory() as session:
            yield session

    @app.post(
        "/checkout/coupons",
        response_model=CouponResponse,
        status_code=status.HTTP_201_CREATED,
    )
    def create_coupon(body: CreateCouponRequest, db: Session = Depends(get_db)) -> CouponResponse:
        svc = CheckoutService(db)
        try:
            coupon = svc.create_coupon(
                code=body.code,
                discount_percent=body.discount_percent,
                expires_at=body.expires_at,
                max_uses=body.max_uses,
                min_order_value=body.min_order_value,
            )
        except CheckoutError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return CouponResponse(
            id=coupon.id,
            code=coupon.code,
            discount_percent=coupon.discount_percent,
            min_order_value=coupon.min_order_value,
            max_uses=coupon.max_uses,
            times_used=coupon.times_used,
            expires_at=coupon.expires_at,
        )

    @app.get("/checkout/coupons/{code}", response_model=CouponResponse)
    def get_coupon(code: str, db: Session = Depends(get_db)) -> CouponResponse:
        coupon = db.execute(
            select(Coupon).where(Coupon.code == code.strip().upper())
        ).scalar_one_or_none()
        if coupon is None:
            raise HTTPException(status_code=404, detail="Coupon not found.")
        return CouponResponse(
            id=coupon.id,
            code=coupon.code,
            discount_percent=coupon.discount_percent,
            min_order_value=coupon.min_order_value,
            max_uses=coupon.max_uses,
            times_used=coupon.times_used,
            expires_at=coupon.expires_at,
        )

    @app.post("/checkout/orders", response_model=OrderResponse)
    def create_order(body: PlaceOrderRequest, db: Session = Depends(get_db)) -> OrderResponse:
        svc = CheckoutService(db)
        try:
            order = svc.place_order(
                customer_email=body.customer_email,
                subtotal=body.subtotal,
                shipping_fee=body.shipping_fee,
                coupon_code=body.coupon_code,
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
''',
                }
            )
            return ImplementationReport(
                role="backend_dev",
                task_id="task-backend-coupons",
                summary="Implemented Coupon/CouponUsage persistence, CheckoutService validation, and coupon API routes.",
                modified_files=[
                    "backend/shop/models.py",
                    "backend/shop/services/checkout_service.py",
                    "backend/shop/api/checkout.py",
                ],
            )

        if role == AgentRole.FRONTEND_DEV:
            await tools["read_file"].ainvoke({"path": "frontend/src/CheckoutPage.tsx"})
            await tools["write_file"].ainvoke(
                {
                    "path": "frontend/src/CheckoutPage.tsx",
                    "content": '''import React, { useState } from "react";

export interface CheckoutFormProps {
  subtotal: number;
  shippingFee?: number;
  onOrderPlaced?: (orderId: number, finalTotal: number, discountAmount: number) => void;
}

export const CheckoutPage: React.FC<CheckoutFormProps> = ({
  subtotal,
  shippingFee = 10,
  onOrderPlaced,
}) => {
  const [email, setEmail] = useState("");
  const [couponCode, setCouponCode] = useState("");
  const [discountAmount, setDiscountAmount] = useState<number>(0);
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
        coupon_code: couponCode.trim() || null,
      }),
    });
    const data = await res.json();
    if (res.ok) {
      setDiscountAmount(data.discount_amount ?? 0);
      setStatusMessage(
        `Order #${data.id} confirmed: $${data.final_total} (Saved $${data.discount_amount})`
      );
      onOrderPlaced?.(data.id, data.final_total, data.discount_amount);
    } else {
      setStatusMessage(data.detail || "Checkout failed");
    }
  };

  return (
    <form onSubmit={handleSubmit} data-testid="checkout-form">
      <h2>Checkout Summary</h2>
      <p>Subtotal: ${subtotal.toFixed(2)}</p>
      {discountAmount > 0 && (
        <p data-testid="discount-line">Discount: -${discountAmount.toFixed(2)}</p>
      )}
      <p>Shipping: ${shippingFee.toFixed(2)}</p>
      <input
        type="email"
        placeholder="Customer email"
        value={email}
        onChange={(e) => setEmail(e.target.value)}
        required
      />
      <input
        type="text"
        placeholder="Discount coupon code (optional)"
        aria-label="Coupon Code"
        value={couponCode}
        onChange={(e) => setCouponCode(e.target.value)}
      />
      <button type="submit">Complete Purchase</button>
      {statusMessage && <div role="status">{statusMessage}</div>}
    </form>
  );
};
''',
                }
            )
            return ImplementationReport(
                role="frontend_dev",
                task_id="task-frontend-coupons",
                summary="Added couponCode input, API submission field, and discount display to CheckoutPage.tsx.",
                modified_files=["frontend/src/CheckoutPage.tsx"],
            )

        if role == AgentRole.QA_ENGINEER:
            await tools["read_file"].ainvoke({"path": "tests/test_checkout.py"})
            await tools["write_file"].ainvoke(
                {
                    "path": "tests/test_checkout.py",
                    "content": '''"""Automated checkout and coupon tests authored by QA Engineer."""

from datetime import UTC, datetime, timedelta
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


def test_percentage_coupon_valid_expired_limit_and_min_order(tmp_path):
    app = create_shop_app(f"sqlite:///{tmp_path / 'coupons.db'}")
    client = TestClient(app)

    future = (datetime.now(UTC) + timedelta(days=2)).isoformat()
    past = (datetime.now(UTC) - timedelta(days=1)).isoformat()

    # Create valid 20% coupon (max_uses=1, min_order_value=100)
    c_resp = client.post(
        "/checkout/coupons",
        json={
            "code": "SAVE20",
            "discount_percent": 20.0,
            "expires_at": future,
            "max_uses": 1,
            "min_order_value": 100.0,
        },
    )
    assert c_resp.status_code == 201

    # Below min_order_value -> 400
    low_resp = client.post(
        "/checkout/orders",
        json={"customer_email": "a@example.com", "subtotal": 50.0, "coupon_code": "SAVE20"},
    )
    assert low_resp.status_code == 400

    # Valid redemption -> 20% off 150 = 30 discount + 10 shipping = 130
    ok_resp = client.post(
        "/checkout/orders",
        json={"customer_email": "a@example.com", "subtotal": 150.0, "coupon_code": "save20"},
    )
    assert ok_resp.status_code == 200
    assert ok_resp.json()["discount_amount"] == 30.0
    assert ok_resp.json()["final_total"] == 130.0

    # Usage limit exhausted -> 400
    exhausted_resp = client.post(
        "/checkout/orders",
        json={"customer_email": "b@example.com", "subtotal": 150.0, "coupon_code": "SAVE20"},
    )
    assert exhausted_resp.status_code == 400

    # Expired coupon -> 400
    client.post(
        "/checkout/coupons",
        json={"code": "OLD10", "discount_percent": 10.0, "expires_at": past},
    )
    exp_resp = client.post(
        "/checkout/orders",
        json={"customer_email": "c@example.com", "subtotal": 150.0, "coupon_code": "OLD10"},
    )
    assert exp_resp.status_code == 400
''',
                }
            )
            await tools["run_tests"].ainvoke({"profile_name": "python_pytest", "extra_args": []})
            return TestReport(
                passed=True,
                total_tests=2,
                passed_tests=2,
                failed_tests=0,
                executed_profiles=["python_pytest"],
                authored_test_files=["tests/test_checkout.py"],
            )

        if role == AgentRole.CODE_REVIEWER:
            await tools["get_git_diff"].ainvoke({})
            return ReviewReport(
                verdict="approved",
                summary="Backend Coupon/CouponUsage persistence, API endpoints, React CheckoutPage UI, and QA tests meet all acceptance criteria.",
                requirement_coverage={
                    "AC1": True,
                    "AC2": True,
                    "AC3": True,
                    "AC4": True,
                    "AC5": True,
                },
                findings=[],
            )

        if role == AgentRole.DEVOPS:
            return PullRequestDraft(
                title="feat(checkout): implement percentage discount coupons across API and UI",
                body_markdown="Adds percentage discount coupons with expiration, usage limit, minimum order validation, usage persistence, React UI input, and automated tests.",
                base_branch="main",
                head_branch="devsquad/checkout-coupons",
                head_commit_sha="",
                diff_sha256="",
                test_evidence_summary="All pytest scenarios passed in isolated sandbox.",
                review_verdict="approved",
            )

        raise AssertionError(role)

    return _handler


@pytest.mark.asyncio
async def test_section_3_ecommerce_coupon_full_workflow_and_hidden_acceptance(
    tmp_path: Path,
) -> None:
    demo_repo = (Path(__file__).resolve().parents[3] / "examples" / "demo-ecommerce").resolve()
    assert demo_repo.is_dir()

    settings = Settings(
        llm_provider="fake_scripted",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'e2e.db'}",
        checkpoint_database_url=f"sqlite:///{tmp_path / 'e2e_ckpt.sqlite'}",
        qdrant_url=":memory:",
        embedding_provider="deterministic_hash",
        workspace_root=tmp_path / "ws",
        artifact_root=tmp_path / "art",
        allowed_local_roots=str(demo_repo.parent),
        sandbox_mode="local_restricted",
    )

    db = DatabaseManager(settings.database_url)
    await db.create_all()
    rag = CodeRetrievalService(settings)
    orchestrator = DevSquadOrchestrator(
        settings=settings,
        db=db,
        retrieval_service=rag,
        llm_factory=LLMFactory(settings, scripted_handler=build_coupon_demo_scripted_agent()),
    )

    async with db.session() as session:
        repo = DevSquadRepository(session)
        project = await repo.create_project(name="demo-ecommerce", repo_url_or_path=str(demo_repo))
        run = await repo.create_run(
            project_id=project.id,
            thread_id="thread-sec3-demo",
            feature_request=SECTION_3_PROMPT,
            base_branch="main",
            budget_config=BudgetConfig().model_dump(),
            budget_consumed=BudgetLedger().model_dump(),
        )
        run_id = run.id
        project_id = project.id

    await orchestrator.execute_or_resume(
        run_id=run_id,
        thread_id="thread-sec3-demo",
        initial_state={
            "run_id": run_id,
            "project_id": project_id,
            "feature_request": SECTION_3_PROMPT,
            "budget": BudgetConfig().model_dump(),
            "budget_consumed": BudgetLedger().model_dump(),
        },
    )

    async with db.session() as session:
        repo = DevSquadRepository(session)
        paused_run = await repo.get_run(run_id)
        assert paused_run is not None
        assert paused_run.status == RunStatus.AWAITING_APPROVAL.value, paused_run.failure_reason
        assert "frontend/src/CheckoutPage.tsx" in paused_run.changed_files
        assert "backend/shop/services/checkout_service.py" in paused_run.changed_files
        approvals = await repo.list_approvals(run_id)
        await repo.decide_approval(
            approvals[0].id, status=ApprovalStatus.APPROVED, decided_by="melih"
        )
        wt_path = Path(paused_run.worktree_path or "")

    await orchestrator.execute_or_resume(
        run_id=run_id,
        thread_id="thread-sec3-demo",
        resume_value={"action": "approve", "skip_remote_push": True},
    )

    async with db.session() as session:
        final_run = await DevSquadRepository(session).get_run(run_id)
        assert final_run is not None
        assert final_run.status == RunStatus.COMPLETED.value

    # --- INDEPENDENT HIDDEN ACCEPTANCE VERIFICATION (Section 12: unseen by agents!) ---
    sys.path.insert(0, str(wt_path / "backend"))
    try:
        spec = importlib.util.spec_from_file_location(
            "modified_checkout_api", wt_path / "backend" / "shop" / "api" / "checkout.py"
        )
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
        shop_app = mod.create_shop_app(f"sqlite:///{tmp_path / 'hidden_eval.db'}")
        client = TestClient(shop_app)

        create_c = client.post(
            "/checkout/coupons",
            json={
                "code": "VIP25",
                "discount_percent": 25.0,
                "expires_at": "2099-01-01T00:00:00Z",
                "max_uses": 2,
                "min_order_value": 80.0,
            },
        )
        assert create_c.status_code == 201
        order_ok = client.post(
            "/checkout/orders",
            json={
                "customer_email": "hidden@eval.dev",
                "subtotal": 200.0,
                "shipping_fee": 15.0,
                "coupon_code": "vip25",
            },
        )
        assert order_ok.status_code == 200
        assert order_ok.json()["discount_amount"] == 50.0
        assert order_ok.json()["final_total"] == 165.0

        # Verify persisted coupon usage incremented to 1
        coupon_state = client.get("/checkout/coupons/VIP25")
        assert coupon_state.status_code == 200
        assert coupon_state.json()["times_used"] == 1

        # Verify React UI file contains couponCode state & input
        tsx_body = (wt_path / "frontend" / "src" / "CheckoutPage.tsx").read_text(encoding="utf-8")
        assert "couponCode" in tsx_body
        assert "coupon_code" in tsx_body
    finally:
        sys.path.pop(0)
        sys.modules.pop("modified_checkout_api", None)
        for mod_name in [k for k in sys.modules if k == "shop" or k.startswith("shop.")]:
            sys.modules.pop(mod_name, None)

    await rag.close()
    await db.dispose()
