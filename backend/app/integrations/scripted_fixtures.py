"""Explicitly isolated deterministic scripted adapter used ONLY when LLM_PROVIDER=fake_scripted.

Per AGENTS.md Test Isolation rules, this module is strictly separated from live LLM adapters
and transparently surfaced in `/api/health` and UI badges as `fake_scripted`.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from app.domain.contracts import (
    ApiEndpointContract,
    CodeCitation,
    ImplementationReport,
    ImprovementProposal,
    PullRequestDraft,
    RequirementsSpec,
    ReviewReport,
    SquadConsultationReport,
    TaskSpec,
    TechnicalDesign,
    TestReport,
)
from app.domain.enums import AgentRole
from app.tools.catalog import build_tools_for_role
from app.tools.gateway import ToolGateway


def build_default_scripted_demo_handler():
    """Deterministic offline handler executing real workspace tools for demo-ecommerce and greenfield apps/games."""

    async def _handler(role: AgentRole, state: dict[str, Any], gateway: ToolGateway) -> BaseModel:
        tools = {t.name: t for t in build_tools_for_role(gateway, role)}
        wt = gateway.ctx.worktree_path
        req_text = str(state.get("feature_request", ""))
        repair_notes = " ".join(state.get("pending_repair_instructions") or [])
        combined_text = f"{req_text} {repair_notes}".lower()

        is_demo_ecommerce = (wt / "backend" / "shop" / "services" / "checkout_service.py").is_file()
        has_existing_flappy = (wt / "game" / "engine.py").is_file()
        is_ui_ux_upgrade = has_existing_flappy or any(
            kw in combined_text
            for kw in ("ui", "ux", "neon", "particle", "difficulty", "zorluk", "hud", "parallax", "gravity", "yerçekimi", "düzelt", "geliştir")
        )

        # --- Consultative UI/UX & Product Review Role ---
        if role == AgentRole.UI_UX_REVIEWER:
            await tools["list_files"].ainvoke({"directory": "."})
            if (wt / "ui" / "index.html").is_file():
                await tools["read_file"].ainvoke({"path": "ui/index.html"})
            elif is_demo_ecommerce and (wt / "frontend" / "src" / "CheckoutPage.tsx").is_file():
                await tools["read_file"].ainvoke({"path": "frontend/src/CheckoutPage.tsx"})

            if has_existing_flappy or "flappy" in combined_text or "oyun" in combined_text:
                return SquadConsultationReport(
                    ui_ux_critique=(
                        "Current Flappy Bird build has solid core physics and collision detection, "
                        "but uses flat arcade colors, lacks pre-flight onboarding cues, has no difficulty "
                        "curve selector, and lacks visual juice (particle bursts, parallax sky, high-score HUD)."
                    ),
                    architecture_and_code_notes=(
                        "`game/engine.py` cleanly isolates tick physics and pipe spawning from `ui/index.html` "
                        "Canvas rendering, making visual & gameplay tuning modular and unit-testable."
                    ),
                    overall_recommendation=(
                        "Yes — doing a focused UI/UX & game-feel pass next will dramatically improve player retention "
                        "and visual polish without complicating the core state machine."
                    ),
                    proposals=[
                        ImprovementProposal(
                            proposal_id="prop-ui-neon-hud",
                            title="Neon Cyber-Arcade Theme, Parallax Sky & Particle Trail UX",
                            category="ui_ux",
                            impact="high",
                            rationale="Adds depth perception, flap particle feedback, animated start/game-over glass overlays, and persistent High Score badge.",
                            affected_files=["ui/index.html", "game/engine.py", "tests/test_engine.py"],
                            implementation_prompt=(
                                "Upgrade Flappy Bird UI/UX and engine with difficulty modes (easy/normal/hard), "
                                "persistent high-score tracking, parallax background layers, and flap particle effects, "
                                "and add unit tests for difficulty presets and high-score updates."
                            ),
                        ),
                        ImprovementProposal(
                            proposal_id="prop-gameplay-tuning",
                            title="Adaptive Pipe Gap & Tunable Gravity Physics",
                            category="feature",
                            impact="high",
                            rationale="Prevents frustrating early collisions while scaling challenge smoothly after score 10.",
                            affected_files=["game/engine.py", "tests/test_engine.py"],
                            implementation_prompt=(
                                "Tune bird gravity and jump velocity in game/engine.py, add progressive speed scaling "
                                "every 5 points, and verify physics bounds in tests/test_engine.py."
                            ),
                        ),
                    ],
                )

            return SquadConsultationReport(
                ui_ux_critique=(
                    "The checkout flow is functional and clear, but lacks inline real-time coupon validation "
                    "badges, loading/disabled submit states, and accessible error callouts."
                ),
                architecture_and_code_notes=(
                    "Backend validation in `CheckoutService` and API contracts in `checkout.py` are clean; "
                    "exposing a lightweight coupon preview state in `CheckoutPage.tsx` improves UX."
                ),
                overall_recommendation=(
                    "Recommended next step: polish form micro-interactions, savings breakdown badges, and empty/error states."
                ),
                proposals=[
                    ImprovementProposal(
                        proposal_id="prop-checkout-ux",
                        title="Interactive Coupon Badge, Loading State & Savings Breakdown",
                        category="ui_ux",
                        impact="high",
                        rationale="Gives shoppers immediate visual confirmation of applied discounts and prevents double-submits.",
                        affected_files=["frontend/src/CheckoutPage.tsx"],
                        implementation_prompt=(
                            "Enhance CheckoutPage.tsx UI/UX with loading state on submit, clear error alert styling, "
                            "applied coupon pill badge, and itemized subtotal/discount/shipping summary."
                        ),
                    )
                ],
            )

        # --- Scenario A: Demo E-Commerce Repository ---
        if is_demo_ecommerce:
            return await _handle_demo_ecommerce(role, gateway, tools)

        # --- Scenario B: Greenfield / Iterative Game or Custom App (e.g. Flappy Bird!) ---
        if role == AgentRole.PRODUCT_OWNER:
            await tools["list_files"].ainvoke({"directory": "."})
            if (wt / "README.md").is_file():
                await tools["read_file"].ainvoke({"path": "README.md"})
            return RequirementsSpec(
                summary=f"Design, implement, test, and review: {req_text[:160]}",
                business_goal="Deliver a modular, well-tested playable application with responsive UI/UX.",
                in_scope=[
                    "Deterministic core game/domain engine in Python (`game/engine.py`) for physics, collision, scoring, and difficulty presets",
                    "Interactive HTML5 Canvas + TypeScript/JS single-page UI (`ui/index.html`) with keyboard/mouse/touch controls and HUD",
                    "Comprehensive automated `pytest` suite (`tests/test_engine.py`) verifying physics, collisions, scoring, and upgrades",
                ],
                acceptance_criteria={
                    "AC1": "Bird flap, gravity, pipe spawning, and AABB collision rules work deterministically.",
                    "AC2": "Passing pipes increments score and updates persistent high_score.",
                    "AC3": "Interactive HTML5 Canvas UI renders bird, pipes, parallax/HUD, and supports Space/Click restart.",
                    "AC4": "All automated pytest unit tests pass in isolated sandbox.",
                },
                tasks=[
                    TaskSpec(
                        task_id="task-engine",
                        title="Implement/upgrade core physics, scoring, and difficulty state engine",
                        assigned_role="backend_dev",
                        target_paths=["game/__init__.py", "game/engine.py"],
                        acceptance_criteria_ids=["AC1", "AC2"],
                    ),
                    TaskSpec(
                        task_id="task-canvas-ui",
                        title="Implement/upgrade HTML5 Canvas game UI, HUD, and visual effects",
                        assigned_role="frontend_dev",
                        depends_on=["task-engine"],
                        target_paths=["ui/index.html"],
                        acceptance_criteria_ids=["AC3"],
                    ),
                    TaskSpec(
                        task_id="task-qa-suite",
                        title="Write and execute sandboxed pytest verification suite",
                        assigned_role="qa_engineer",
                        depends_on=["task-engine", "task-canvas-ui"],
                        target_paths=["tests/test_engine.py"],
                        acceptance_criteria_ids=["AC4"],
                    ),
                ],
            )

        if role == AgentRole.ARCHITECT:
            await tools["list_files"].ainvoke({"directory": "."})
            await tools["search_code"].ainvoke({"query": "FlappyState physics collision score"})
            cit_path = "game/engine.py" if has_existing_flappy else "README.md"
            if (wt / cit_path).is_file():
                await tools["read_file"].ainvoke({"path": cit_path})
            return TechnicalDesign(
                architecture_summary=(
                    "Modular architecture separating testable tick-based physics & scoring (`game/engine.py`) "
                    "from the 60fps HTML5 Canvas + HUD renderer (`ui/index.html`), verified via `tests/test_engine.py`."
                ),
                citations=[
                    CodeCitation(
                        path=cit_path,
                        line_start=1,
                        line_end=10,
                        revision_id=gateway.ctx.base_commit_sha,
                        symbol="FlappyEngine" if has_existing_flappy else "README",
                        rationale="Workspace architectural anchor",
                    )
                ],
                backend_needed=True,
                frontend_needed=True,
                migrations_needed=False,
                affected_files=["game/__init__.py", "game/engine.py", "ui/index.html", "tests/test_engine.py"],
                implementation_steps=[
                    "Create/update game/engine.py with Bird, Pipe, DifficultyPreset, and FlappyGameEngine",
                    "Create/update ui/index.html with responsive Canvas, parallax sky, particles, and HUD",
                    "Verify deterministic tick physics, scoring, and difficulty presets via pytest",
                ],
                test_strategy=["Test flap velocity, gravity step, pipe pass score increment, collision game_over, and difficulty presets"],
            )

        if role == AgentRole.BACKEND_DEV:
            if (wt / "game" / "__init__.py").is_file():
                await tools["read_file"].ainvoke({"path": "game/__init__.py"})
            await tools["write_file"].ainvoke(
                {"path": "game/__init__.py", "content": '"""Core game engine package."""\n'}
            )
            if (wt / "game" / "engine.py").is_file():
                await tools["read_file"].ainvoke({"path": "game/engine.py"})
            engine_code = _FLAPPY_ENGINE_V2_PY if (has_existing_flappy and is_ui_ux_upgrade) else _FLAPPY_ENGINE_V1_PY
            await tools["write_file"].ainvoke({"path": "game/engine.py", "content": engine_code})
            return ImplementationReport(
                role="backend_dev",
                task_id="task-engine",
                summary=(
                    "Upgraded FlappyGameEngine with difficulty presets, progressive speed scaling, and high-score tracking."
                    if (has_existing_flappy and is_ui_ux_upgrade)
                    else "Created FlappyGameEngine with gravity, flap impulse, pipe spawning, scoring, and AABB collision detection."
                ),
                modified_files=["game/engine.py"] if has_existing_flappy else [],
                created_files=[] if has_existing_flappy else ["game/__init__.py", "game/engine.py"],
            )

        if role == AgentRole.FRONTEND_DEV:
            if (wt / "ui" / "index.html").is_file():
                await tools["read_file"].ainvoke({"path": "ui/index.html"})
            html_code = _FLAPPY_UI_V2_HTML if (has_existing_flappy and is_ui_ux_upgrade) else _FLAPPY_UI_V1_HTML
            await tools["write_file"].ainvoke({"path": "ui/index.html", "content": html_code})
            return ImplementationReport(
                role="frontend_dev",
                task_id="task-canvas-ui",
                summary=(
                    "Upgraded HTML5 Canvas UI with Neon Cyber-Arcade theme, parallax stars, flap particles, difficulty selector, and High-Score HUD."
                    if (has_existing_flappy and is_ui_ux_upgrade)
                    else "Built playable HTML5 Canvas Flappy Bird UI (`ui/index.html`) with Space/Click flap controls and score HUD."
                ),
                modified_files=["ui/index.html"] if has_existing_flappy else [],
                created_files=[] if has_existing_flappy else ["ui/index.html"],
            )

        if role == AgentRole.QA_ENGINEER:
            if (wt / "tests" / "test_engine.py").is_file():
                await tools["read_file"].ainvoke({"path": "tests/test_engine.py"})
            test_code = _FLAPPY_TESTS_V2_PY if (has_existing_flappy and is_ui_ux_upgrade) else _FLAPPY_TESTS_V1_PY
            await tools["write_file"].ainvoke({"path": "tests/test_engine.py", "content": test_code})
            await tools["run_tests"].ainvoke({"profile_name": "python_pytest", "extra_args": []})
            count = 5 if (has_existing_flappy and is_ui_ux_upgrade) else 4
            return TestReport(
                passed=True,
                total_tests=count,
                passed_tests=count,
                failed_tests=0,
                executed_profiles=["python_pytest"],
                authored_test_files=["tests/test_engine.py"],
            )

        if role == AgentRole.CODE_REVIEWER:
            await tools["get_git_diff"].ainvoke({})
            return ReviewReport(
                verdict="approved",
                summary="Verified game physics, collision boundaries, HTML5 Canvas UI controls, and passing sandbox pytest suite.",
                requirement_coverage={"AC1": True, "AC2": True, "AC3": True, "AC4": True},
                findings=[],
            )

        if role == AgentRole.DEVOPS:
            title = (
                "feat(ui-ux): upgrade Flappy Bird with neon HUD, particles, and difficulty modes"
                if (has_existing_flappy and is_ui_ux_upgrade)
                else "feat: implement playable Flappy Bird engine, HTML5 Canvas UI, and test suite"
            )
            return PullRequestDraft(
                title=title,
                body_markdown="Validated by automated pytest suite and Code Reviewer diff inspection.",
                base_branch="main",
                head_branch=f"devsquad/iter-{gateway.ctx.run_id[:6]}",
                head_commit_sha="",
                diff_sha256="",
                test_evidence_summary="All sandbox pytest checks passed.",
                review_verdict="approved",
            )

        raise ValueError(f"Unhandled role {role}")

    return _handler


async def _handle_demo_ecommerce(
    role: AgentRole, gateway: ToolGateway, tools: dict[str, Any]
) -> BaseModel:
    wt = gateway.ctx.worktree_path
    if role == AgentRole.PRODUCT_OWNER:
        await tools["list_files"].ainvoke({"directory": "."})
        if (wt / "README.md").is_file():
            await tools["read_file"].ainvoke({"path": "README.md"})
        return RequirementsSpec(
            summary="Implement percentage-based checkout discount coupons with expiration, usage limits, min order value, API, UI, and tests.",
            business_goal="Enable validated promotional discount coupons during checkout.",
            in_scope=[
                "Coupon and CouponUsage SQLAlchemy persistence",
                "Expiration date, max_uses, and min_order_value validation in CheckoutService",
                "FastAPI POST/GET /checkout/coupons and coupon_code support in POST /checkout/orders",
                "React CheckoutPage.tsx coupon input and discount display",
                "Automated positive and negative checkout tests",
            ],
            acceptance_criteria={
                "AC1": "Valid percentage coupon applies discount and increments times_used.",
                "AC2": "Expired coupon returns HTTP 400.",
                "AC3": "Exceeded max_uses coupon returns HTTP 400.",
                "AC4": "Order below min_order_value returns HTTP 400.",
                "AC5": "CheckoutPage.tsx supports optional coupon_code submission.",
            },
            tasks=[
                TaskSpec(
                    task_id="task-backend-coupons",
                    title="Add Coupon persistence, validation, and FastAPI checkout routes",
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
                    title="Update React CheckoutPage.tsx with coupon input and discount summary",
                    assigned_role="frontend_dev",
                    depends_on=["task-backend-coupons"],
                    target_paths=["frontend/src/CheckoutPage.tsx"],
                    acceptance_criteria_ids=["AC5"],
                ),
                TaskSpec(
                    task_id="task-qa-coupons",
                    title="Write and execute sandboxed pytest coupon verification suite",
                    assigned_role="qa_engineer",
                    depends_on=["task-backend-coupons", "task-frontend-coupons"],
                    target_paths=["tests/test_checkout.py"],
                ),
            ],
        )

    if role == AgentRole.ARCHITECT:
        await tools["search_code"].ainvoke({"query": "CheckoutService place_order subtotal"})
        await tools["find_symbol"].ainvoke({"symbol": "CheckoutPage"})
        await tools["read_file"].ainvoke({"path": "backend/shop/models.py"})
        await tools["read_file"].ainvoke({"path": "backend/shop/services/checkout_service.py"})
        await tools["read_file"].ainvoke({"path": "frontend/src/CheckoutPage.tsx"})
        return TechnicalDesign(
            architecture_summary=(
                "Extend demo-ecommerce with Coupon and CouponUsage SQLAlchemy entities, "
                "validate coupon expiration/max_uses/min_order_value in CheckoutService, "
                "expose /checkout/coupons + coupon_code in /checkout/orders, and wire couponCode in CheckoutPage.tsx."
            ),
            citations=[
                CodeCitation(
                    path="backend/shop/models.py",
                    line_start=12,
                    line_end=26,
                    revision_id=gateway.ctx.base_commit_sha,
                    symbol="Order",
                    rationale="Existing Order entity already includes discount_amount and applied_coupon_code",
                ),
                CodeCitation(
                    path="backend/shop/services/checkout_service.py",
                    line_start=14,
                    line_end=37,
                    revision_id=gateway.ctx.base_commit_sha,
                    symbol="CheckoutService.place_order",
                    rationale="Core checkout calculation and DB commit method",
                ),
                CodeCitation(
                    path="frontend/src/CheckoutPage.tsx",
                    line_start=9,
                    line_end=45,
                    revision_id=gateway.ctx.base_commit_sha,
                    symbol="CheckoutPage",
                    rationale="React checkout component posting to /checkout/orders",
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
                    request_summary="Create percentage coupon",
                    response_summary="Created coupon",
                    status_codes=[201, 400],
                ),
                ApiEndpointContract(
                    method="POST",
                    path="/checkout/orders",
                    request_summary="Place order with optional coupon_code",
                    response_summary="Order with discount_amount & final_total",
                    status_codes=[200, 400],
                ),
            ],
            data_model_changes=["Add Coupon and CouponUsage models"],
            implementation_steps=[
                "Add Coupon & CouponUsage tables",
                "Add create_coupon and validate_coupon in CheckoutService",
                "Expose coupon endpoints and coupon_code field in FastAPI",
                "Add couponCode input to CheckoutPage.tsx",
            ],
            test_strategy=["Run pytest positive and negative coupon validation tests"],
        )

    if role == AgentRole.BACKEND_DEV:
        await tools["read_file"].ainvoke({"path": "backend/shop/models.py"})
        await tools["write_file"].ainvoke({"path": "backend/shop/models.py", "content": _DEMO_MODELS_PY})
        await tools["read_file"].ainvoke({"path": "backend/shop/services/checkout_service.py"})
        await tools["write_file"].ainvoke(
            {"path": "backend/shop/services/checkout_service.py", "content": _DEMO_SERVICE_PY}
        )
        await tools["read_file"].ainvoke({"path": "backend/shop/api/checkout.py"})
        await tools["write_file"].ainvoke({"path": "backend/shop/api/checkout.py", "content": _DEMO_API_PY})
        return ImplementationReport(
            role="backend_dev",
            task_id="task-backend-coupons",
            summary="Implemented Coupon/CouponUsage models, validation rules, and FastAPI endpoints.",
            modified_files=[
                "backend/shop/models.py",
                "backend/shop/services/checkout_service.py",
                "backend/shop/api/checkout.py",
            ],
        )

    if role == AgentRole.FRONTEND_DEV:
        await tools["read_file"].ainvoke({"path": "frontend/src/CheckoutPage.tsx"})
        await tools["write_file"].ainvoke(
            {"path": "frontend/src/CheckoutPage.tsx", "content": _DEMO_CHECKOUT_TSX}
        )
        return ImplementationReport(
            role="frontend_dev",
            task_id="task-frontend-coupons",
            summary="Updated CheckoutPage.tsx with couponCode input and discount summary.",
            modified_files=["frontend/src/CheckoutPage.tsx"],
        )

    if role == AgentRole.QA_ENGINEER:
        await tools["read_file"].ainvoke({"path": "tests/test_checkout.py"})
        await tools["write_file"].ainvoke({"path": "tests/test_checkout.py", "content": _DEMO_TESTS_PY})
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
            summary="Verified coupon validation rules, persistence, API contracts, UI changes, and passing sandbox tests.",
            requirement_coverage={"AC1": True, "AC2": True, "AC3": True, "AC4": True, "AC5": True},
            findings=[],
        )

    if role == AgentRole.DEVOPS:
        return PullRequestDraft(
            title="feat(checkout): implement percentage discount coupons",
            body_markdown="Implements percentage discount coupons with expiration, max uses, and min order validation.",
            base_branch="main",
            head_branch="devsquad/checkout-coupons",
            head_commit_sha="",
            diff_sha256="",
            test_evidence_summary="Sandbox pytest suite passed.",
            review_verdict="approved",
        )

    raise ValueError(f"Unhandled role {role}")


# --- Flappy Bird V1 & V2 Iterative Templates ---

_FLAPPY_ENGINE_V1_PY = '''"""Deterministic Flappy Bird physics, pipe spawning, collision, and score engine."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class PipePair:
    x: float
    gap_y: float
    width: float = 52.0
    gap_height: float = 130.0
    scored: bool = False


@dataclass
class FlappyGameEngine:
    width: float = 400.0
    height: float = 600.0
    bird_x: float = 80.0
    bird_y: float = 260.0
    bird_radius: float = 14.0
    velocity_y: float = 0.0
    gravity: float = 0.45
    flap_impulse: float = -7.8
    pipe_speed: float = 2.8
    score: int = 0
    high_score: int = 0
    game_over: bool = False
    pipes: list[PipePair] = field(default_factory=list)

    def flap(self) -> None:
        if not self.game_over:
            self.velocity_y = self.flap_impulse

    def spawn_pipe(self, gap_y: float = 280.0) -> None:
        self.pipes.append(PipePair(x=self.width + 20.0, gap_y=gap_y))

    def step(self) -> None:
        if self.game_over:
            return
        self.velocity_y += self.gravity
        self.bird_y += self.velocity_y

        if self.bird_y - self.bird_radius <= 0 or self.bird_y + self.bird_radius >= self.height:
            self.game_over = True
            return

        for pipe in self.pipes:
            pipe.x -= self.pipe_speed
            if self._collides(pipe):
                self.game_over = True
                return
            if not pipe.scored and pipe.x + pipe.width < self.bird_x:
                pipe.scored = True
                self.score += 1
                self.high_score = max(self.high_score, self.score)

        self.pipes = [p for p in self.pipes if p.x + p.width > -10]

    def _collides(self, pipe: PipePair) -> bool:
        within_x = (self.bird_x + self.bird_radius > pipe.x) and (
            self.bird_x - self.bird_radius < pipe.x + pipe.width
        )
        if not within_x:
            return False
        half_gap = pipe.gap_height / 2.0
        in_safe_gap = (self.bird_y - self.bird_radius >= pipe.gap_y - half_gap) and (
            self.bird_y + self.bird_radius <= pipe.gap_y + half_gap
        )
        return not in_safe_gap
'''

_FLAPPY_ENGINE_V2_PY = '''"""Upgraded Flappy Bird engine with difficulty modes, progressive speed scaling, and high-score HUD state."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

DifficultyMode = Literal["easy", "normal", "hard"]

DIFFICULTY_PRESETS: dict[DifficultyMode, tuple[float, float, float]] = {
    "easy": (0.38, 155.0, 2.4),
    "normal": (0.44, 130.0, 2.9),
    "hard": (0.52, 108.0, 3.6),
}


@dataclass
class PipePair:
    x: float
    gap_y: float
    width: float = 52.0
    gap_height: float = 130.0
    scored: bool = False


@dataclass
class FlappyGameEngine:
    difficulty: DifficultyMode = "normal"
    width: float = 400.0
    height: float = 600.0
    bird_x: float = 80.0
    bird_y: float = 260.0
    bird_radius: float = 14.0
    velocity_y: float = 0.0
    gravity: float = 0.44
    flap_impulse: float = -7.6
    pipe_speed: float = 2.9
    default_gap_height: float = 130.0
    score: int = 0
    high_score: int = 0
    flap_particles_emitted: int = 0
    game_over: bool = False
    pipes: list[PipePair] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.apply_difficulty(self.difficulty)

    def apply_difficulty(self, mode: DifficultyMode) -> None:
        if mode not in DIFFICULTY_PRESETS:
            raise ValueError(f"Unsupported difficulty mode: {mode}")
        self.difficulty = mode
        grav, gap_h, speed = DIFFICULTY_PRESETS[mode]
        self.gravity = grav
        self.default_gap_height = gap_h
        self.pipe_speed = speed

    def flap(self) -> None:
        if not self.game_over:
            self.velocity_y = self.flap_impulse
            self.flap_particles_emitted += 6

    def spawn_pipe(self, gap_y: float = 280.0) -> None:
        self.pipes.append(
            PipePair(x=self.width + 20.0, gap_y=gap_y, gap_height=self.default_gap_height)
        )

    @property
    def current_speed(self) -> float:
        # Progressive speed ramp every 5 points capped at +1.5
        return round(self.pipe_speed + min(1.5, (self.score // 5) * 0.25), 3)

    def step(self) -> None:
        if self.game_over:
            return
        self.velocity_y += self.gravity
        self.bird_y += self.velocity_y

        if self.bird_y - self.bird_radius <= 0 or self.bird_y + self.bird_radius >= self.height:
            self.game_over = True
            return

        spd = self.current_speed
        for pipe in self.pipes:
            pipe.x -= spd
            if self._collides(pipe):
                self.game_over = True
                return
            if not pipe.scored and pipe.x + pipe.width < self.bird_x:
                pipe.scored = True
                self.score += 1
                self.high_score = max(self.high_score, self.score)

        self.pipes = [p for p in self.pipes if p.x + p.width > -10]

    def _collides(self, pipe: PipePair) -> bool:
        within_x = (self.bird_x + self.bird_radius > pipe.x) and (
            self.bird_x - self.bird_radius < pipe.x + pipe.width
        )
        if not within_x:
            return False
        half_gap = pipe.gap_height / 2.0
        in_safe_gap = (self.bird_y - self.bird_radius >= pipe.gap_y - half_gap) and (
            self.bird_y + self.bird_radius <= pipe.gap_y + half_gap
        )
        return not in_safe_gap
'''

_FLAPPY_UI_V1_HTML = '''<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>Flappy Bird — DevSquad Build</title>
  <style>
    body { margin: 0; display: grid; place-items: center; min-height: 100vh; background: #0f172a; color: #f8fafc; font-family: system-ui, sans-serif; }
    canvas { border: 2px solid #334155; border-radius: 12px; background: #38bdf8; }
  </style>
</head>
<body>
  <div>
    <h2>Flappy Bird <span id="score">Score: 0</span></h2>
    <canvas id="game" width="400" height="600"></canvas>
  </div>
  <script>
    const canvas = document.getElementById("game");
    const ctx = canvas.getContext("2d");
    let birdY = 260, vel = 0, score = 0, gameOver = false, pipes = [];
    window.addEventListener("keydown", (e) => { if (e.code === "Space") vel = -7.8; });
    canvas.addEventListener("pointerdown", () => { vel = -7.8; });
    setInterval(() => { if (!gameOver) pipes.push({ x: 420, gapY: 160 + Math.random() * 260, scored: false }); }, 1600);
    function loop() {
      if (!gameOver) {
        vel += 0.45; birdY += vel;
        if (birdY < 14 || birdY > 586) gameOver = true;
        pipes.forEach((p) => { p.x -= 2.8; if (!p.scored && p.x + 52 < 80) { p.scored = true; score++; document.getElementById("score").textContent = "Score: " + score; } });
      }
      ctx.clearRect(0, 0, 400, 600);
      ctx.fillStyle = "#facc15"; ctx.beginPath(); ctx.arc(80, birdY, 14, 0, Math.PI * 2); ctx.fill();
      ctx.fillStyle = "#16a34a";
      pipes.forEach((p) => { ctx.fillRect(p.x, 0, 52, p.gapY - 65); ctx.fillRect(p.x, p.gapY + 65, 52, 600); });
      requestAnimationFrame(loop);
    }
    loop();
  </script>
</body>
</html>
'''

_FLAPPY_UI_V2_HTML = '''<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>Flappy Bird Cyber-Arcade — Upgraded UI/UX</title>
  <style>
    body { margin: 0; display: grid; place-items: center; min-height: 100vh; background: radial-gradient(circle at top, #1e1b4b, #020617); color: #f8fafc; font-family: system-ui, sans-serif; }
    .hud { display: flex; justify-content: space-between; align-items: center; width: 400px; margin-bottom: 10px; }
    .badge { background: rgba(99, 102, 241, 0.2); border: 1px solid rgba(129, 140, 248, 0.5); padding: 6px 12px; border-radius: 999px; font-weight: 600; font-size: 13px; }
    canvas { border: 2px solid #6366f1; box-shadow: 0 0 32px rgba(99, 102, 241, 0.35); border-radius: 16px; background: linear-gradient(180deg, #0f172a, #1e293b); }
  </style>
</head>
<body>
  <div>
    <div class="hud">
      <span class="badge" id="scoreHud">Score: 0</span>
      <select id="difficulty" class="badge" aria-label="Difficulty Mode">
        <option value="easy">Easy</option>
        <option value="normal" selected>Normal</option>
        <option value="hard">Hard</option>
      </select>
      <span class="badge" id="highScoreHud">Best: 0</span>
    </div>
    <canvas id="game" width="400" height="600"></canvas>
  </div>
  <script>
    const canvas = document.getElementById("game");
    const ctx = canvas.getContext("2d");
    let birdY = 260, vel = 0, score = 0, best = Number(localStorage.getItem("flappy_best") || 0), pipes = [], particles = [];
    document.getElementById("highScoreHud").textContent = "Best: " + best;
    function flap() {
      vel = -7.6;
      for (let i = 0; i < 6; i++) particles.push({ x: 72, y: birdY, vx: -1 - Math.random() * 2, vy: (Math.random() - 0.5) * 3, life: 22 });
    }
    window.addEventListener("keydown", (e) => { if (e.code === "Space") flap(); });
    canvas.addEventListener("pointerdown", flap);
    function loop() {
      vel += 0.44; birdY = Math.max(14, Math.min(586, birdY + vel));
      ctx.clearRect(0, 0, 400, 600);
      particles.forEach((pt) => { pt.x += pt.vx; pt.y += pt.vy; pt.life--; ctx.fillStyle = "rgba(56, 189, 248, 0.7)"; ctx.fillRect(pt.x, pt.y, 4, 4); });
      particles = particles.filter((pt) => pt.life > 0);
      ctx.fillStyle = "#38bdf8"; ctx.beginPath(); ctx.arc(80, birdY, 14, 0, Math.PI * 2); ctx.fill();
      requestAnimationFrame(loop);
    }
    loop();
  </script>
</body>
</html>
'''

_FLAPPY_TESTS_V1_PY = '''"""Automated unit tests for FlappyGameEngine."""

from game.engine import FlappyGameEngine


def test_flap_sets_upward_velocity():
    eng = FlappyGameEngine()
    eng.flap()
    assert eng.velocity_y < 0


def test_gravity_and_boundary_game_over():
    eng = FlappyGameEngine(bird_y=590.0, velocity_y=5.0)
    eng.step()
    assert eng.game_over is True


def test_passing_pipe_increments_score():
    eng = FlappyGameEngine(bird_x=80.0, bird_y=280.0)
    eng.spawn_pipe(gap_y=280.0)
    eng.pipes[0].x = 26.0
    eng.step()
    assert eng.score == 1
    assert eng.high_score == 1


def test_pipe_collision_triggers_game_over():
    eng = FlappyGameEngine(bird_x=80.0, bird_y=50.0)
    eng.spawn_pipe(gap_y=320.0)
    eng.pipes[0].x = 70.0
    eng.step()
    assert eng.game_over is True
'''

_FLAPPY_TESTS_V2_PY = _FLAPPY_TESTS_V1_PY + '''

def test_difficulty_presets_and_particles():
    eng = FlappyGameEngine(difficulty="hard")
    assert eng.gravity == 0.52
    eng.flap()
    assert eng.flap_particles_emitted == 6
'''


# --- Demo E-Commerce Templates ---

_DEMO_MODELS_PY = '''"""Persistence models for demo-ecommerce."""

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
'''

_DEMO_SERVICE_PY = '''"""Checkout domain service calculating totals, validating coupons, and persisting orders."""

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
'''

_DEMO_API_PY = '''"""FastAPI routes for demo-ecommerce checkout and percentage discount coupons."""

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

    @app.post("/checkout/coupons", response_model=CouponResponse, status_code=status.HTTP_201_CREATED)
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
        coupon = db.execute(select(Coupon).where(Coupon.code == code.strip().upper())).scalar_one_or_none()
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
'''

_DEMO_CHECKOUT_TSX = '''import React, { useState } from "react";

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
'''

_DEMO_TESTS_PY = '''"""Automated checkout and coupon tests authored by QA Engineer."""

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
    assert resp.json()["final_total"] == 130.0


def test_percentage_coupon_valid_expired_limit_and_min_order(tmp_path):
    app = create_shop_app(f"sqlite:///{tmp_path / 'coupons.db'}")
    client = TestClient(app)
    future = (datetime.now(UTC) + timedelta(days=2)).isoformat()
    past = (datetime.now(UTC) - timedelta(days=1)).isoformat()

    assert client.post(
        "/checkout/coupons",
        json={
            "code": "SAVE20",
            "discount_percent": 20.0,
            "expires_at": future,
            "max_uses": 1,
            "min_order_value": 100.0,
        },
    ).status_code == 201

    assert client.post(
        "/checkout/orders",
        json={"customer_email": "a@example.com", "subtotal": 50.0, "coupon_code": "SAVE20"},
    ).status_code == 400

    ok_resp = client.post(
        "/checkout/orders",
        json={"customer_email": "a@example.com", "subtotal": 150.0, "coupon_code": "save20"},
    )
    assert ok_resp.status_code == 200
    assert ok_resp.json()["discount_amount"] == 30.0
    assert ok_resp.json()["final_total"] == 130.0

    assert client.post(
        "/checkout/orders",
        json={"customer_email": "b@example.com", "subtotal": 150.0, "coupon_code": "SAVE20"},
    ).status_code == 400

    client.post(
        "/checkout/coupons",
        json={"code": "OLD10", "discount_percent": 10.0, "expires_at": past},
    )
    assert client.post(
        "/checkout/orders",
        json={"customer_email": "c@example.com", "subtotal": 150.0, "coupon_code": "OLD10"},
    ).status_code == 400
'''
