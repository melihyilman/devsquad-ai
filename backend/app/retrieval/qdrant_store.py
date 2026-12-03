"""Qdrant vector store managing dense + sparse hybrid collections, payload filters, and incremental upserts."""

from __future__ import annotations

import re
from typing import Any

from qdrant_client import AsyncQdrantClient, models

from app.config import Settings
from app.retrieval.chunking import CodeChunk
from app.retrieval.embeddings import DenseEmbeddingAdapter, compute_sparse_bm25_vector
from app.retrieval.reranker import RankedChunkHit


def sanitize_collection_component(value: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_]+", "_", value).strip("_").lower()[:48]


class QdrantHybridStore:
    """Async Qdrant adapter supporting both Qdrant Server and embedded local Qdrant storage."""

    def __init__(self, settings: Settings, dense_adapter: DenseEmbeddingAdapter) -> None:
        self.settings = settings
        self.dense = dense_adapter
        self._is_embedded = bool(settings.qdrant_url == ":memory:" or settings.qdrant_local_path)
        if settings.qdrant_url == ":memory:":
            self.client = AsyncQdrantClient(location=":memory:")
        elif settings.qdrant_local_path:
            self.client = AsyncQdrantClient(path=settings.qdrant_local_path)
        else:
            api_key = settings.qdrant_api_key.get_secret_value() if settings.qdrant_api_key else None
            self.client = AsyncQdrantClient(url=settings.qdrant_url, api_key=api_key)

    def collection_name(self) -> str:
        model_slug = sanitize_collection_component(
            f"{self.dense.provider_name}_{self.dense.model_name}_{self.dense.dimension}"
        )
        return f"{self.settings.qdrant_collection_prefix}_{model_slug}"

    async def ensure_collection(self) -> str:
        coll = self.collection_name()
        exists = await self.client.collection_exists(coll)
        if not exists:
            await self.client.create_collection(
                collection_name=coll,
                vectors_config={
                    "dense": models.VectorParams(
                        size=self.dense.dimension,
                        distance=models.Distance.COSINE,
                    )
                },
                sparse_vectors_config={
                    "sparse": models.SparseVectorParams(
                        modifier=models.Modifier.IDF,
                    )
                },
            )
            if not self._is_embedded:
                for field_name in ("project_id", "repository_id", "revision_id", "path", "language", "symbol", "kind"):
                    await self.client.create_payload_index(
                        collection_name=coll,
                        field_name=field_name,
                        field_schema=models.PayloadSchemaType.KEYWORD,
                    )
        return coll

    async def delete_paths_for_revision(
        self,
        *,
        project_id: str,
        repository_id: str,
        revision_id: str,
        paths: list[str],
    ) -> None:
        if not paths:
            return
        coll = await self.ensure_collection()
        await self.client.delete(
            collection_name=coll,
            points_selector=models.FilterSelector(
                filter=models.Filter(
                    must=[
                        models.FieldCondition(key="project_id", match=models.MatchValue(value=project_id)),
                        models.FieldCondition(key="repository_id", match=models.MatchValue(value=repository_id)),
                        models.FieldCondition(key="revision_id", match=models.MatchValue(value=revision_id)),
                        models.FieldCondition(key="path", match=models.MatchAny(any=paths)),
                    ]
                )
            ),
        )

    async def upsert_chunks(
        self,
        *,
        project_id: str,
        repository_id: str,
        revision_id: str,
        chunks: list[CodeChunk],
        batch_size: int = 64,
    ) -> int:
        if not chunks:
            return 0
        coll = await self.ensure_collection()
        total = 0
        for start in range(0, len(chunks), batch_size):
            batch = chunks[start : start + batch_size]
            texts = [f"{c.path} | {c.symbol}\n{c.content}" for c in batch]
            dense_vecs = self.dense.embed_documents(texts)
            points: list[models.PointStruct] = []
            for chunk, d_vec in zip(batch, dense_vecs, strict=True):
                s_vec = compute_sparse_bm25_vector(f"{chunk.path} {chunk.symbol} {chunk.content}")
                points.append(
                    models.PointStruct(
                        id=chunk.chunk_id,
                        vector={
                            "dense": d_vec,
                            "sparse": s_vec,
                        },
                        payload=chunk.to_payload(
                            project_id=project_id,
                            repository_id=repository_id,
                            revision_id=revision_id,
                            embedding_model=f"{self.dense.provider_name}:{self.dense.model_name}",
                        ),
                    )
                )
            await self.client.upsert(collection_name=coll, points=points, wait=True)
            total += len(points)
        return total

    async def search(
        self,
        *,
        project_id: str,
        repository_id: str,
        revision_id: str,
        query: str,
        limit: int = 16,
        prefetch_limit: int = 24,
        mode: str = "hybrid",  # "hybrid" | "dense" | "sparse"
        language_filter: str | None = None,
        path_prefix: str | None = None,
    ) -> list[RankedChunkHit]:
        coll = await self.ensure_collection()
        must_conditions: list[Any] = [
            models.FieldCondition(key="project_id", match=models.MatchValue(value=project_id)),
            models.FieldCondition(key="repository_id", match=models.MatchValue(value=repository_id)),
            models.FieldCondition(key="revision_id", match=models.MatchValue(value=revision_id)),
        ]
        if language_filter:
            must_conditions.append(
                models.FieldCondition(key="language", match=models.MatchValue(value=language_filter))
            )

        q_filter = models.Filter(must=must_conditions)
        dense_query = self.dense.embed_query(query)
        sparse_query = compute_sparse_bm25_vector(query)

        if mode == "dense":
            resp = await self.client.query_points(
                collection_name=coll,
                query=dense_query,
                using="dense",
                query_filter=q_filter,
                limit=limit,
                with_payload=True,
            )
        elif mode == "sparse":
            resp = await self.client.query_points(
                collection_name=coll,
                query=sparse_query,
                using="sparse",
                query_filter=q_filter,
                limit=limit,
                with_payload=True,
            )
        else:
            resp = await self.client.query_points(
                collection_name=coll,
                prefetch=[
                    models.Prefetch(
                        query=dense_query,
                        using="dense",
                        filter=q_filter,
                        limit=prefetch_limit,
                    ),
                    models.Prefetch(
                        query=sparse_query,
                        using="sparse",
                        filter=q_filter,
                        limit=prefetch_limit,
                    ),
                ],
                query=models.FusionQuery(fusion=models.Fusion.RRF),
                query_filter=q_filter,
                limit=limit,
                with_payload=True,
            )

        hits: list[RankedChunkHit] = []
        for point in resp.points:
            payload = point.payload or {}
            path = str(payload.get("path", ""))
            if path_prefix and not path.startswith(path_prefix):
                continue
            score = float(point.score or 0.0)
            hits.append(
                RankedChunkHit(
                    path=path,
                    language=str(payload.get("language", "text")),
                    symbol=str(payload.get("symbol", "")),
                    kind=str(payload.get("kind", "block")),
                    line_start=int(payload.get("line_start", 1)),
                    line_end=int(payload.get("line_end", 1)),
                    revision_id=str(payload.get("revision_id", revision_id)),
                    content=str(payload.get("content", "")),
                    fusion_score=score,
                    rerank_score=score,
                    source_layer="qdrant",
                )
            )
        return hits

    async def close(self) -> None:
        await self.client.close()
