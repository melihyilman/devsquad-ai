"""Provider-agnostic LangChain chat model factory, cost estimator, and usage tracking callbacks."""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

from langchain_core.callbacks import AsyncCallbackHandler
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.outputs import LLMResult
from pydantic import BaseModel

from app.config import Settings
from app.domain.contracts import BudgetConfig, BudgetLedger
from app.domain.enums import AgentRole
from app.domain.errors import BudgetExhaustedError, DevSquadError
from app.persistence.db import DatabaseManager
from app.persistence.repositories import DevSquadRepository
from app.tools.gateway import ToolGateway

# Approximate per-1M token pricing table (USD) for transparent budget enforcement
MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "gemini-2.5-pro": (1.25, 10.00),
    "gemini-2.5-flash": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "gpt-4o-mini": (0.15, 0.60),
    "claude-3-7-sonnet": (3.00, 15.00),
    "claude-sonnet-4": (3.00, 15.00),
}


def estimate_cost_usd(provider: str, model_name: str, input_tokens: int, output_tokens: int) -> float:
    if provider in {"ollama", "fake_scripted"}:
        return 0.0
    in_rate, out_rate = (1.50, 6.00)
    for prefix, rates in MODEL_PRICING_PER_1M.items():
        if model_name.startswith(prefix):
            in_rate, out_rate = rates
            break
    cost = (input_tokens / 1_000_000.0) * in_rate + (output_tokens / 1_000_000.0) * out_rate
    return round(cost, 6)


class UsageTrackingCallbackHandler(AsyncCallbackHandler):
    """Records real token usage, latency, and USD cost per LLM invocation and enforces budgets."""

    def __init__(
        self,
        *,
        run_id: str,
        role: AgentRole,
        provider: str,
        model_name: str,
        db: DatabaseManager,
        budget_config: BudgetConfig,
        budget_ledger: BudgetLedger,
    ) -> None:
        self.run_id = run_id
        self.role = role
        self.provider = provider
        self.model_name = model_name
        self.db = db
        self.budget_config = budget_config
        self.budget_ledger = budget_ledger
        self._start_ts: float = time.perf_counter()

    async def on_llm_start(self, serialized: dict[str, Any], prompts: list[str], **kwargs: Any) -> None:
        self._start_ts = time.perf_counter()

    async def on_chat_model_start(
        self, serialized: dict[str, Any], messages: list[list[Any]], **kwargs: Any
    ) -> None:
        self._start_ts = time.perf_counter()

    async def on_llm_end(self, response: LLMResult, **kwargs: Any) -> None:
        latency_ms = int((time.perf_counter() - self._start_ts) * 1000)
        in_tok = 0
        out_tok = 0

        if response.llm_output and isinstance(response.llm_output, dict):
            usage = response.llm_output.get("token_usage") or response.llm_output.get("usage") or {}
            in_tok = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
            out_tok = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)

        if in_tok == 0 and out_tok == 0:
            for gen_list in response.generations:
                for gen in gen_list:
                    msg = getattr(gen, "message", None)
                    usage_meta = getattr(msg, "usage_metadata", None)
                    if isinstance(usage_meta, dict):
                        in_tok += int(usage_meta.get("input_tokens", 0))
                        out_tok += int(usage_meta.get("output_tokens", 0))

        cost = estimate_cost_usd(self.provider, self.model_name, in_tok, out_tok)
        self.budget_ledger.input_tokens += in_tok
        self.budget_ledger.output_tokens += out_tok
        self.budget_ledger.total_tokens += in_tok + out_tok
        self.budget_ledger.estimated_cost_usd = round(
            self.budget_ledger.estimated_cost_usd + cost, 6
        )

        async with self.db.session() as session:
            repo = DevSquadRepository(session)
            await repo.record_usage(
                run_id=self.run_id,
                agent_role=self.role.value,
                provider=self.provider,
                model_name=self.model_name,
                input_tokens=in_tok,
                output_tokens=out_tok,
                latency_ms=latency_ms,
                estimated_cost_usd=cost,
            )


ScriptedRoleCallback = Callable[
    [AgentRole, dict[str, Any], ToolGateway], Awaitable[BaseModel]
]


class ScriptedModelAdapter(Protocol):
    """Deterministic scripted role handler used strictly in CI/contract/eval fixture tests."""

    async def invoke_role(
        self, role: AgentRole, state: dict[str, Any], gateway: ToolGateway
    ) -> BaseModel: ...


class LLMFactory:
    """Creates role-configured LangChain BaseChatModels or deterministic test adapters."""

    def __init__(
        self,
        settings: Settings,
        *,
        scripted_handler: ScriptedRoleCallback | None = None,
    ) -> None:
        self.settings = settings
        self.scripted_handler = scripted_handler

    @property
    def is_scripted(self) -> bool:
        return self.settings.llm_provider == "fake_scripted"

    def resolve_model_name(self, role: AgentRole) -> str:
        if role == AgentRole.ARCHITECT and self.settings.architect_llm_model:
            return self.settings.architect_llm_model
        if role == AgentRole.CODE_REVIEWER and self.settings.reviewer_llm_model:
            return self.settings.reviewer_llm_model
        if role in {AgentRole.BACKEND_DEV, AgentRole.FRONTEND_DEV} and self.settings.developer_llm_model:
            return self.settings.developer_llm_model
        return self.settings.llm_model

    def create_chat_model(self, role: AgentRole) -> BaseChatModel:
        provider = self.settings.llm_provider
        model_name = self.resolve_model_name(role)
        temp = self.settings.llm_temperature
        api_key = (
            self.settings.llm_api_key.get_secret_value().strip()
            if self.settings.llm_api_key
            else ""
        )

        if provider == "gemini":
            if not api_key:
                raise DevSquadError("LLM_API_KEY is required when LLM_PROVIDER=gemini", code="llm_key_missing")
            from langchain_google_genai import ChatGoogleGenerativeAI

            return ChatGoogleGenerativeAI(
                model=model_name,
                google_api_key=api_key,
                temperature=temp,
            )

        if provider == "openai":
            if not api_key:
                raise DevSquadError("LLM_API_KEY is required when LLM_PROVIDER=openai", code="llm_key_missing")
            from langchain_openai import ChatOpenAI

            return ChatOpenAI(model=model_name, api_key=api_key, temperature=temp)  # type: ignore[arg-type]

        if provider == "openai_compatible":
            from langchain_openai import ChatOpenAI

            return ChatOpenAI(
                model=model_name,
                api_key=api_key or "not-needed",  # type: ignore[arg-type]
                base_url=self.settings.llm_base_url,
                temperature=temp,
            )

        if provider == "anthropic":
            if not api_key:
                raise DevSquadError(
                    "LLM_API_KEY is required when LLM_PROVIDER=anthropic", code="llm_key_missing"
                )
            from langchain_anthropic import ChatAnthropic

            return ChatAnthropic(model_name=model_name, api_key=api_key, temperature=temp)  # type: ignore[arg-type,call-arg]

        if provider == "ollama":
            from langchain_ollama import ChatOllama

            return ChatOllama(
                model=model_name,
                base_url=self.settings.llm_base_url or "http://localhost:11434",
                temperature=temp,
                client_kwargs={"trust_env": False},
                async_client_kwargs={"trust_env": False},
            )

        raise DevSquadError(f"Unsupported chat model provider for live invocation: {provider!r}")

    @staticmethod
    def enforce_budget_limits(config: BudgetConfig, ledger: BudgetLedger, elapsed_seconds: float) -> None:
        if ledger.agent_iterations > config.max_agent_iterations:
            raise BudgetExhaustedError(
                f"Exceeded max_agent_iterations ({config.max_agent_iterations})."
            )
        if ledger.tool_calls > config.max_tool_calls:
            raise BudgetExhaustedError(f"Exceeded max_tool_calls ({config.max_tool_calls}).")
        if ledger.total_tokens > config.max_run_tokens:
            raise BudgetExhaustedError(f"Exceeded max_run_tokens ({config.max_run_tokens}).")
        if ledger.estimated_cost_usd > config.max_run_cost_usd:
            raise BudgetExhaustedError(
                f"Exceeded max_run_cost_usd (${config.max_run_cost_usd:.2f})."
            )
        if elapsed_seconds > config.max_run_seconds:
            raise BudgetExhaustedError(f"Exceeded max_run_seconds ({config.max_run_seconds}s).")
