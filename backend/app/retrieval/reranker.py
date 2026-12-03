"""Cross-encoder and code-aware reranking strategies for hybrid retrieval fusion."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.config import Settings
from app.retrieval.embeddings import tokenize_code_identifiers


@dataclass(slots=True)
class RankedChunkHit:
    """Retrieved and reranked source chunk with full citation evidence."""

    path: str
    language: str
    symbol: str
    kind: str
    line_start: int
    line_end: int
    revision_id: str
    content: str
    fusion_score: float
    rerank_score: float
    source_layer: str = "qdrant"  # "qdrant" | "worktree_overlay"

    def to_evidence_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "language": self.language,
            "symbol": self.symbol,
            "kind": self.kind,
            "line_start": self.line_start,
            "line_end": self.line_end,
            "revision_id": self.revision_id,
            "content": self.content,
            "fusion_score": round(self.fusion_score, 4),
            "rerank_score": round(self.rerank_score, 4),
            "source_layer": self.source_layer,
        }


class RerankerService:
    """Reranks RRF hybrid candidates using FastEmbed Cross-Encoder or code-aware symbol scoring."""

    def __init__(self, settings: Settings) -> None:
        self.provider = settings.reranker_provider
        self.model_name = settings.reranker_model
        self._cross_encoder: Any = None
        if self.provider == "fastembed":
            from fastembed.rerank.cross_encoder import TextCrossEncoder

            self._cross_encoder = TextCrossEncoder(model_name=self.model_name)

    def rerank(self, query: str, candidates: list[RankedChunkHit], *, top_k: int) -> list[RankedChunkHit]:
        if not candidates:
            return []

        if self.provider == "none":
            ordered = sorted(candidates, key=lambda c: c.fusion_score, reverse=True)
            return ordered[:top_k]

        if self.provider == "fastembed" and self._cross_encoder is not None:
            docs = [f"{c.path} {c.symbol}\n{c.content}" for c in candidates]
            scores = list(self._cross_encoder.rerank(query, docs))
            for cand, ce_score in zip(candidates, scores, strict=False):
                cand.rerank_score = float(ce_score)
            return sorted(candidates, key=lambda c: c.rerank_score, reverse=True)[:top_k]

        # Code-aware symbol + lexical + RRF hybrid reranker
        q_tokens = set(tokenize_code_identifiers(query))
        q_lower = query.lower()
        for cand in candidates:
            sym_tokens = set(tokenize_code_identifiers(cand.symbol))
            path_tokens = set(tokenize_code_identifiers(cand.path))
            body_tokens = set(tokenize_code_identifiers(cand.content))

            overlap_body = len(q_tokens & body_tokens) / max(1, len(q_tokens))
            overlap_sym = len(q_tokens & sym_tokens) / max(1, len(q_tokens))
            overlap_path = len(q_tokens & path_tokens) / max(1, len(q_tokens))
            exact_symbol_bonus = (
                0.35 if cand.symbol and cand.symbol.lower() in q_lower and cand.symbol != "<module>" else 0.0
            )
            test_penalty = -0.05 if "test" in cand.path.lower() and "test" not in q_lower else 0.0

            cand.rerank_score = (
                0.45 * cand.fusion_score
                + 0.25 * overlap_body
                + 0.20 * overlap_sym
                + 0.10 * overlap_path
                + exact_symbol_bonus
                + test_penalty
            )

        return sorted(candidates, key=lambda c: c.rerank_score, reverse=True)[:top_k]
