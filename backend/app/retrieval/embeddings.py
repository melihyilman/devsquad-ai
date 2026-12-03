"""Dense and sparse (BM25/identifier) embedding adapters for hybrid Qdrant Code RAG."""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from typing import Any, Protocol

from qdrant_client import models

from app.config import Settings

_IDENTIFIER_SPLIT_RE = re.compile(r"[A-Za-z0-9_]+")
_CAMEL_SPLIT_RE = re.compile(r"[A-Z]?[a-z]+|[A-Z]+(?=[A-Z]|$)|\d+")


def tokenize_code_identifiers(text: str) -> list[str]:
    """Tokenize code/text preserving both exact snake_case/CamelCase symbols and subtokens."""
    tokens: list[str] = []
    for raw in _IDENTIFIER_SPLIT_RE.findall(text):
        lowered = raw.lower()
        if len(lowered) >= 2:
            tokens.append(lowered)
        # Split snake_case and CamelCase for partial semantic/identifier recall
        for part in raw.split("_"):
            for sub in _CAMEL_SPLIT_RE.findall(part):
                sub_l = sub.lower()
                if len(sub_l) >= 2 and sub_l != lowered:
                    tokens.append(sub_l)
    return tokens


def compute_sparse_bm25_vector(text: str, *, vocab_buckets: int = 262_144) -> models.SparseVector:
    """Compute a deterministic sparse TF/sublinear-BM25 vector ideal for exact code identifiers."""
    tokens = tokenize_code_identifiers(text)
    if not tokens:
        return models.SparseVector(indices=[0], values=[0.01])

    counts = Counter(tokens)
    bucket_weights: dict[int, float] = {}
    for tok, freq in counts.items():
        # Sublinear TF scaling: 1 + ln(freq), boosted for multi-part code identifiers
        weight = 1.0 + math.log(freq)
        if "_" in tok or len(tok) >= 8:
            weight *= 1.35
        digest = int.from_bytes(hashlib.blake2b(tok.encode("utf-8"), digest_size=4).digest(), "little")
        idx = (digest % (vocab_buckets - 1)) + 1
        bucket_weights[idx] = bucket_weights.get(idx, 0.0) + weight

    sorted_items = sorted(bucket_weights.items())
    return models.SparseVector(
        indices=[idx for idx, _ in sorted_items],
        values=[round(val, 4) for _, val in sorted_items],
    )


class DenseEmbeddingAdapter(Protocol):
    """Protocol for dense vector embedding adapters."""

    provider_name: str
    model_name: str
    dimension: int

    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    def embed_query(self, query: str) -> list[float]: ...


class DeterministicCodeHashEmbeddings:
    """Fast, offline character/subtoken n-gram dense embeddings for deterministic CI & local fallback."""

    def __init__(self, dimension: int = 384) -> None:
        self.provider_name = "deterministic_hash"
        self.model_name = f"code-ngram-hash-{dimension}"
        self.dimension = dimension

    def _embed_one(self, text: str) -> list[float]:
        vec = [0.0] * self.dimension
        tokens = tokenize_code_identifiers(text)
        features: list[tuple[str, float]] = [(t, 1.5) for t in tokens]
        # Add 3-char n-grams for fuzzy semantic overlap
        compact = " ".join(tokens)[:2000]
        for i in range(max(0, len(compact) - 2)):
            features.append((compact[i : i + 3], 0.35))

        if not features:
            vec[0] = 1.0
            return vec

        for feat, weight in features:
            h = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
            idx = int.from_bytes(h[:4], "little") % self.dimension
            sign = 1.0 if (h[4] & 1) == 0 else -1.0
            vec[idx] += sign * weight

        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._embed_one(t) for t in texts]

    def embed_query(self, query: str) -> list[float]:
        return self._embed_one(query)


class FastEmbedDenseAdapter:
    """Local ONNX embeddings using Qdrant FastEmbed."""

    def __init__(self, model_name: str = "BAAI/bge-small-en-v1.5", dimension: int = 384) -> None:
        from fastembed import TextEmbedding

        self.provider_name = "fastembed"
        self.model_name = model_name
        self.dimension = dimension
        self._model = TextEmbedding(model_name=model_name)

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [vec.tolist() for vec in self._model.embed(texts)]

    def embed_query(self, query: str) -> list[float]:
        return next(iter(self._model.query_embed(query))).tolist()


class LangChainEmbeddingsAdapter:
    """Wraps LangChain Embeddings (OpenAI, Google Gemini, Ollama) into DenseEmbeddingAdapter."""

    def __init__(self, provider_name: str, model_name: str, dimension: int, lc_embeddings: object) -> None:
        self.provider_name = provider_name
        self.model_name = model_name
        self.dimension = dimension
        self._lc: Any = lc_embeddings

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return list(self._lc.embed_documents(texts))

    def embed_query(self, query: str) -> list[float]:
        return list(self._lc.embed_query(query))


def build_dense_embedding_adapter(settings: Settings) -> DenseEmbeddingAdapter:
    """Instantiate the configured dense embedding adapter via LangChain or FastEmbed."""
    provider = settings.embedding_provider
    if provider == "deterministic_hash":
        return DeterministicCodeHashEmbeddings(dimension=settings.embedding_dimension)

    if provider == "fastembed":
        return FastEmbedDenseAdapter(
            model_name=settings.embedding_model,
            dimension=settings.embedding_dimension,
        )

    if provider == "openai":
        from langchain_openai import OpenAIEmbeddings

        api_key = (
            settings.embedding_api_key.get_secret_value()
            if settings.embedding_api_key
            else (settings.llm_api_key.get_secret_value() if settings.llm_api_key else "")
        )
        lc_openai = OpenAIEmbeddings(model=settings.embedding_model, api_key=api_key)  # type: ignore[arg-type]
        return LangChainEmbeddingsAdapter(
            "openai", settings.embedding_model, settings.embedding_dimension, lc_openai
        )

    if provider == "gemini":
        from langchain_google_genai import GoogleGenerativeAIEmbeddings

        api_key = (
            settings.embedding_api_key.get_secret_value()
            if settings.embedding_api_key
            else (settings.llm_api_key.get_secret_value() if settings.llm_api_key else "")
        )
        lc_gemini = GoogleGenerativeAIEmbeddings(
            model=settings.embedding_model,
            api_key=api_key,  # type: ignore[arg-type]
        )
        return LangChainEmbeddingsAdapter(
            "gemini", settings.embedding_model, settings.embedding_dimension, lc_gemini
        )

    if provider == "ollama":
        from langchain_ollama import OllamaEmbeddings

        lc_ollama = OllamaEmbeddings(
            model=settings.embedding_model,
            base_url=settings.llm_base_url or "http://localhost:11434",
            client_kwargs={"trust_env": False},
        )
        return LangChainEmbeddingsAdapter(
            "ollama", settings.embedding_model, settings.embedding_dimension, lc_ollama
        )

    return DeterministicCodeHashEmbeddings(dimension=settings.embedding_dimension)
