"""Typed platform configuration with secret protection and budget ceilings."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Centralized validated configuration for DevSquad AI."""

    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Core platform
    app_env: Literal["development", "test", "production"] = "development"
    app_host: str = "0.0.0.0"
    app_port: int = 8000
    log_level: str = "INFO"
    log_json: bool = False
    devsquad_api_key: SecretStr = SecretStr("devsquad-local-dev-key-change-me")
    require_auth: bool = False
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    # LLM providers
    llm_provider: Literal[
        "gemini", "openai", "anthropic", "openai_compatible", "ollama", "fake_scripted"
    ] = "gemini"
    llm_model: str = "gemini-2.5-pro"
    llm_api_key: SecretStr | None = None
    llm_base_url: str | None = None
    llm_temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    architect_llm_model: str | None = None
    reviewer_llm_model: str | None = None
    developer_llm_model: str | None = None

    # Embeddings & RAG
    embedding_provider: Literal["fastembed", "openai", "gemini", "ollama", "deterministic_hash"] = (
        "fastembed"
    )
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_dimension: int = Field(default=384, ge=32, le=4096)
    embedding_api_key: SecretStr | None = None
    sparse_embedding_model: str = "Qdrant/bm25"
    reranker_provider: Literal["fastembed", "heuristic", "none"] = "heuristic"
    reranker_model: str = "BAAI/bge-reranker-base"
    rag_top_k: int = Field(default=8, ge=1, le=50)
    rag_prefetch_k: int = Field(default=24, ge=4, le=100)
    rag_max_chunk_chars: int = Field(default=2400, ge=400, le=12000)
    rag_max_file_bytes: int = Field(default=524_288, ge=4096)

    # Persistence & Stores
    database_url: str = "postgresql+asyncpg://devsquad:devsquad@localhost:5432/devsquad"
    checkpoint_database_url: str = "postgresql://devsquad:devsquad@localhost:5432/devsquad"
    qdrant_url: str = "http://localhost:6333"
    qdrant_local_path: str | None = None
    qdrant_api_key: SecretStr | None = None
    qdrant_collection_prefix: str = "devsquad_code"
    redis_url: str = "redis://localhost:6379/0"
    use_in_memory_queue: bool = False

    # GitHub integration
    github_token: SecretStr | None = None
    github_api_base_url: str = "https://api.github.com"
    github_allowed_repos: str = ""

    # Workspace & Sandbox
    workspace_root: Path = Path(".devsquad_data/workspaces")
    artifact_root: Path = Path(".devsquad_data/artifacts")
    allowed_local_roots: str = "examples,.devsquad_data"
    sandbox_mode: Literal["docker", "local_restricted"] = "docker"
    sandbox_python_image: str = "devsquad-sandbox-python:latest"
    sandbox_node_image: str = "devsquad-sandbox-node:latest"
    sandbox_network_policy: Literal["none", "bridge"] = "none"
    sandbox_memory_limit: str = "1g"
    sandbox_cpu_limit: float = Field(default=2.0, gt=0.1, le=16.0)
    sandbox_timeout_seconds: int = Field(default=180, ge=5, le=1800)

    # Hard Workflow Budgets (Server-side enforced)
    max_agent_iterations: int = Field(default=25, ge=1, le=200)
    max_tool_calls: int = Field(default=80, ge=1, le=500)
    max_repair_attempts: int = Field(default=3, ge=0, le=15)
    max_run_seconds: int = Field(default=900, ge=10, le=7200)
    max_run_tokens: int = Field(default=250_000, ge=1000)
    max_run_cost_usd: float = Field(default=5.0, ge=0.01)

    # Observability
    langsmith_tracing: bool = False
    langsmith_api_key: SecretStr | None = None
    langsmith_project: str = "devsquad-ai"
    otel_exporter_otlp_endpoint: str | None = None

    @field_validator("workspace_root", "artifact_root", mode="before")
    @classmethod
    def _expand_path(cls, value: str | Path) -> Path:
        return Path(value).expanduser().resolve()

    @property
    def cors_origin_list(self) -> list[str]:
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]

    @property
    def allowed_local_root_paths(self) -> list[Path]:
        roots: list[Path] = []
        for raw in self.allowed_local_roots.split(","):
            cleaned = raw.strip()
            if cleaned:
                roots.append(Path(cleaned).expanduser().resolve())
        roots.append(self.workspace_root)
        roots.append((self.workspace_root.parent / "projects").resolve())
        return roots

    @property
    def github_allowed_repo_set(self) -> set[str]:
        return {r.strip().lower() for r in self.github_allowed_repos.split(",") if r.strip()}

    def collect_secret_values(self) -> list[str]:
        """Return non-empty configured secret values for log/event scrubbing."""
        candidates = [
            self.devsquad_api_key,
            self.llm_api_key,
            self.embedding_api_key,
            self.qdrant_api_key,
            self.github_token,
            self.langsmith_api_key,
        ]
        values: list[str] = []
        for secret in candidates:
            if secret is not None:
                raw = secret.get_secret_value().strip()
                if len(raw) >= 8:
                    values.append(raw)
        return values


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
