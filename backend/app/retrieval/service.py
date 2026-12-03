"""High-level Code RAG service combining incremental indexing, working-tree overlay, RRF, and LangChain Retriever."""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from pathlib import Path

from langchain_core.callbacks import AsyncCallbackManagerForRetrieverRun, CallbackManagerForRetrieverRun
from langchain_core.documents import Document
from langchain_core.retrievers import BaseRetriever
from pydantic import ConfigDict

from app.config import Settings
from app.retrieval.chunking import CodeChunk, CodeChunker, SymbolLocation
from app.retrieval.embeddings import (
    DenseEmbeddingAdapter,
    build_dense_embedding_adapter,
    tokenize_code_identifiers,
)
from app.retrieval.exclusion import IngestionExclusionPolicy
from app.retrieval.qdrant_store import QdrantHybridStore
from app.retrieval.reranker import RankedChunkHit, RerankerService


@dataclass(slots=True)
class IndexingSummary:
    """Result statistics of a repository indexing or incremental reindexing run."""

    collection_name: str
    revision_id: str
    total_eligible_files: int
    reindexed_files: int
    unchanged_files: int
    deleted_files: int
    upserted_chunks: int
    file_hashes: dict[str, str]


def _cosine_sim(vec_a: list[float], vec_b: list[float]) -> float:
    dot = sum(a * b for a, b in zip(vec_a, vec_b, strict=False))
    norm_a = math.sqrt(sum(a * a for a in vec_a)) or 1.0
    norm_b = math.sqrt(sum(b * b for b in vec_b)) or 1.0
    return dot / (norm_a * norm_b)


class CodeRetrievalService:
    """Manages Code RAG ingestion, incremental updates, working-tree overlay, and hybrid search."""

    def __init__(
        self,
        settings: Settings,
        *,
        dense_adapter: DenseEmbeddingAdapter | None = None,
        store: QdrantHybridStore | None = None,
        reranker: RerankerService | None = None,
    ) -> None:
        self.settings = settings
        self.dense = dense_adapter or build_dense_embedding_adapter(settings)
        self.store = store or QdrantHybridStore(settings, self.dense)
        self.reranker = reranker or RerankerService(settings)
        self.chunker = CodeChunker(max_chunk_chars=settings.rag_max_chunk_chars)

    async def index_repository(
        self,
        *,
        repo_root: Path,
        project_id: str,
        repository_id: str,
        revision_id: str,
        previous_file_hashes: dict[str, str] | None = None,
    ) -> IndexingSummary:
        """Index or incrementally reindex a repository revision into Qdrant."""
        policy = IngestionExclusionPolicy(repo_root, max_file_bytes=self.settings.rag_max_file_bytes)
        eligible = policy.iter_eligible_files()
        prev_hashes = previous_file_hashes or {}
        current_hashes: dict[str, str] = {}

        changed_chunks: list[CodeChunk] = []
        changed_paths: list[str] = []
        unchanged_count = 0

        for rel_path, abs_path in eligible:
            raw_text = abs_path.read_text(encoding="utf-8", errors="ignore")
            f_hash = hashlib.sha256(raw_text.encode("utf-8", errors="ignore")).hexdigest()
            current_hashes[rel_path] = f_hash

            if prev_hashes.get(rel_path) == f_hash:
                unchanged_count += 1
                continue

            changed_paths.append(rel_path)
            language = policy.detect_language(rel_path)
            file_chunks = self.chunker.chunk_file(
                project_id=project_id,
                revision_id=revision_id,
                path=rel_path,
                language=language,
                source=raw_text,
            )
            changed_chunks.extend(file_chunks)

        deleted_paths = [p for p in prev_hashes if p not in current_hashes]
        stale_paths = changed_paths + deleted_paths
        if stale_paths and prev_hashes:
            await self.store.delete_paths_for_revision(
                project_id=project_id,
                repository_id=repository_id,
                revision_id=revision_id,
                paths=stale_paths,
            )

        upserted = await self.store.upsert_chunks(
            project_id=project_id,
            repository_id=repository_id,
            revision_id=revision_id,
            chunks=changed_chunks,
        )
        collection_name = await self.store.ensure_collection()
        return IndexingSummary(
            collection_name=collection_name,
            revision_id=revision_id,
            total_eligible_files=len(eligible),
            reindexed_files=len(changed_paths),
            unchanged_files=unchanged_count,
            deleted_files=len(deleted_paths),
            upserted_chunks=upserted,
            file_hashes=current_hashes,
        )

    async def search_code(
        self,
        *,
        project_id: str,
        repository_id: str,
        revision_id: str,
        query: str,
        top_k: int | None = None,
        mode: str = "hybrid",
        language_filter: str | None = None,
        path_prefix: str | None = None,
        worktree_root: Path | None = None,
        base_file_hashes: dict[str, str] | None = None,
    ) -> list[RankedChunkHit]:
        """Execute hybrid Qdrant search merged with live working-tree overlay and reranked."""
        effective_k = top_k or self.settings.rag_top_k
        prefetch_k = max(self.settings.rag_prefetch_k, effective_k * 2)

        qdrant_hits = await self.store.search(
            project_id=project_id,
            repository_id=repository_id,
            revision_id=revision_id,
            query=query,
            limit=prefetch_k,
            prefetch_limit=prefetch_k,
            mode=mode,
            language_filter=language_filter,
            path_prefix=path_prefix,
        )

        # Apply Working-Tree Overlay so modified/deleted files never return stale RAG evidence
        if worktree_root is not None and base_file_hashes is not None:
            dirty_paths, deleted_paths, overlay_hits = self._compute_worktree_overlay(
                worktree_root=worktree_root,
                project_id=project_id,
                base_file_hashes=base_file_hashes,
                query=query,
                language_filter=language_filter,
                path_prefix=path_prefix,
            )
            shadowed = dirty_paths | deleted_paths
            qdrant_hits = [h for h in qdrant_hits if h.path not in shadowed]
            qdrant_hits.extend(overlay_hits)

        return self.reranker.rerank(query, qdrant_hits, top_k=effective_k)

    def _compute_worktree_overlay(
        self,
        *,
        worktree_root: Path,
        project_id: str,
        base_file_hashes: dict[str, str],
        query: str,
        language_filter: str | None,
        path_prefix: str | None,
    ) -> tuple[set[str], set[str], list[RankedChunkHit]]:
        policy = IngestionExclusionPolicy(worktree_root, max_file_bytes=self.settings.rag_max_file_bytes)
        eligible = dict(policy.iter_eligible_files())
        deleted_paths = {p for p in base_file_hashes if p not in eligible}
        dirty_paths: set[str] = set()
        dirty_chunks: list[CodeChunk] = []

        for rel_path, abs_path in eligible.items():
            if path_prefix and not rel_path.startswith(path_prefix):
                continue
            raw_text = abs_path.read_text(encoding="utf-8", errors="ignore")
            f_hash = hashlib.sha256(raw_text.encode("utf-8", errors="ignore")).hexdigest()
            if base_file_hashes.get(rel_path) != f_hash:
                dirty_paths.add(rel_path)
                lang = policy.detect_language(rel_path)
                if language_filter and lang != language_filter:
                    continue
                dirty_chunks.extend(
                    self.chunker.chunk_file(
                        project_id=project_id,
                        revision_id="worktree-dirty",
                        path=rel_path,
                        language=lang,
                        source=raw_text,
                    )
                )

        if not dirty_chunks:
            return dirty_paths, deleted_paths, []

        q_vec = self.dense.embed_query(query)
        q_tokens = set(tokenize_code_identifiers(query))
        chunk_vecs = self.dense.embed_documents([f"{c.path} | {c.symbol}\n{c.content}" for c in dirty_chunks])

        overlay_hits: list[RankedChunkHit] = []
        for chunk, c_vec in zip(dirty_chunks, chunk_vecs, strict=True):
            cos = max(0.0, _cosine_sim(q_vec, c_vec))
            c_tokens = set(tokenize_code_identifiers(f"{chunk.path} {chunk.symbol} {chunk.content}"))
            lex = len(q_tokens & c_tokens) / max(1, len(q_tokens))
            hybrid_overlay_score = 0.55 * cos + 0.45 * lex
            overlay_hits.append(
                RankedChunkHit(
                    path=chunk.path,
                    language=chunk.language,
                    symbol=chunk.symbol,
                    kind=chunk.kind,
                    line_start=chunk.line_start,
                    line_end=chunk.line_end,
                    revision_id="worktree-dirty",
                    content=chunk.content,
                    fusion_score=hybrid_overlay_score,
                    rerank_score=hybrid_overlay_score,
                    source_layer="worktree_overlay",
                )
            )
        return dirty_paths, deleted_paths, overlay_hits

    def find_symbols_in_workspace(
        self, worktree_root: Path, symbol_query: str, *, exact: bool = False
    ) -> list[SymbolLocation]:
        """Locate AST/Tree-sitter symbol definitions across an eligible workspace."""
        policy = IngestionExclusionPolicy(worktree_root, max_file_bytes=self.settings.rag_max_file_bytes)
        q_lower = symbol_query.lower()
        matches: list[SymbolLocation] = []
        for rel_path, abs_path in policy.iter_eligible_files():
            lang = policy.detect_language(rel_path)
            if lang not in {"python", "typescript", "tsx", "javascript"}:
                continue
            source = abs_path.read_text(encoding="utf-8", errors="ignore")
            for sym in self.chunker.extract_symbols(path=rel_path, language=lang, source=source):
                if exact:
                    if sym.name == symbol_query or sym.qualified_name == symbol_query:
                        matches.append(sym)
                elif q_lower in sym.name.lower() or q_lower in sym.qualified_name.lower():
                    matches.append(sym)
        return matches

    def as_langchain_retriever(
        self,
        *,
        project_id: str,
        repository_id: str,
        revision_id: str,
        top_k: int | None = None,
    ) -> DevSquadLangChainRetriever:
        return DevSquadLangChainRetriever(
            service=self,
            project_id=project_id,
            repository_id=repository_id,
            revision_id=revision_id,
            top_k=top_k or self.settings.rag_top_k,
        )

    async def close(self) -> None:
        await self.store.close()


class DevSquadLangChainRetriever(BaseRetriever):
    """LangChain BaseRetriever adapter exposing grounded Code RAG results as Documents."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    service: CodeRetrievalService
    project_id: str
    repository_id: str
    revision_id: str
    top_k: int = 8

    def _get_relevant_documents(
        self, query: str, *, run_manager: CallbackManagerForRetrieverRun | None = None
    ) -> list[Document]:
        raise NotImplementedError("Use async ainvoke() on DevSquadLangChainRetriever.")

    async def _aget_relevant_documents(
        self, query: str, *, run_manager: AsyncCallbackManagerForRetrieverRun | None = None
    ) -> list[Document]:
        hits = await self.service.search_code(
            project_id=self.project_id,
            repository_id=self.repository_id,
            revision_id=self.revision_id,
            query=query,
            top_k=self.top_k,
        )
        return [
            Document(
                page_content=hit.content,
                metadata=hit.to_evidence_dict(),
            )
            for hit in hits
        ]
