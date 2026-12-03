"""Unit & Qdrant integration tests for Phase 2 Code RAG, AST/Tree-sitter, Hybrid RRF, isolation, and overlay."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.config import Settings
from app.retrieval.service import CodeRetrievalService


def _create_sample_repo(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / ".gitignore").write_text("ignored_dir/\n*.secret.txt\n", encoding="utf-8")
    (root / ".env").write_text("OPENAI_API_KEY=sk-live-do-not-index-1234567890", encoding="utf-8")
    (root / ".env.example").write_text("OPENAI_API_KEY=\n", encoding="utf-8")
    (root / "ignored_dir").mkdir()
    (root / "ignored_dir" / "skip.py").write_text("def secret_ignored(): pass\n", encoding="utf-8")
    (root / "node_modules").mkdir()
    (root / "node_modules" / "pkg.js").write_text("export function vendored() {}\n", encoding="utf-8")

    (root / "app" / "services").mkdir(parents=True)
    (root / "app" / "services" / "checkout_service.py").write_text(
        '''"""Checkout orchestration service."""
from decimal import Decimal


class CheckoutService:
    """Calculates order totals and processes payment authorization."""

    def calculate_order_total(self, subtotal: Decimal, shipping_fee: Decimal) -> Decimal:
        if subtotal < Decimal("0"):
            raise ValueError("Subtotal cannot be negative")
        return subtotal + shipping_fee
''',
        encoding="utf-8",
    )

    (root / "frontend" / "src").mkdir(parents=True)
    (root / "frontend" / "src" / "CheckoutForm.tsx").write_text(
        """import React from 'react';

export interface CheckoutProps {
  subtotalCents: number;
}

export function CheckoutSummaryCard({ subtotalCents }: CheckoutProps) {
  return <div data-testid="subtotal">{subtotalCents / 100}</div>;
}
""",
        encoding="utf-8",
    )
    (root / "README.md").write_text(
        "# Sample E-Commerce\n\n## Checkout Architecture\nOrders flow through CheckoutService.\n",
        encoding="utf-8",
    )


@pytest.mark.asyncio
async def test_code_rag_exclusion_hybrid_search_isolation_and_overlay(tmp_path: Path) -> None:
    repo_a = tmp_path / "repo_a"
    repo_b = tmp_path / "repo_b"
    _create_sample_repo(repo_a)
    repo_b.mkdir()
    (repo_b / "foreign.py").write_text(
        "def calculate_order_total_foreign_tenant():\n    return 999999\n",
        encoding="utf-8",
    )

    settings = Settings(
        qdrant_url=":memory:",
        embedding_provider="deterministic_hash",
        embedding_dimension=256,
        reranker_provider="heuristic",
    )
    rag = CodeRetrievalService(settings)

    # 1. Initial index of repo_a and repo_b
    summary_a = await rag.index_repository(
        repo_root=repo_a,
        project_id="proj-a",
        repository_id="repo-a",
        revision_id="sha-1",
    )
    await rag.index_repository(
        repo_root=repo_b,
        project_id="proj-b",
        repository_id="repo-b",
        revision_id="sha-1",
    )

    # Excluded files (.env, ignored_dir, node_modules) must never be indexed
    assert ".env" not in summary_a.file_hashes
    assert ".env.example" in summary_a.file_hashes
    assert "ignored_dir/skip.py" not in summary_a.file_hashes
    assert "node_modules/pkg.js" not in summary_a.file_hashes
    assert summary_a.upserted_chunks >= 4

    # 2. Hybrid search finds exact symbol + Python method and enforces cross-project isolation
    hits = await rag.search_code(
        project_id="proj-a",
        repository_id="repo-a",
        revision_id="sha-1",
        query="CheckoutService.calculate_order_total subtotal",
        top_k=5,
    )
    assert len(hits) >= 1
    assert hits[0].path == "app/services/checkout_service.py"
    assert "CheckoutService" in hits[0].symbol
    assert all(h.path != "foreign.py" for h in hits)

    # 3. TypeScript TSX symbol extraction & retrieval
    ts_symbols = rag.find_symbols_in_workspace(repo_a, "CheckoutSummaryCard")
    assert len(ts_symbols) == 1
    assert ts_symbols[0].path == "frontend/src/CheckoutForm.tsx"

    # 4. LangChain BaseRetriever integration returns grounded Documents
    lc_retriever = rag.as_langchain_retriever(
        project_id="proj-a", repository_id="repo-a", revision_id="sha-1", top_k=3
    )
    lc_docs = await lc_retriever.ainvoke("CheckoutSummaryCard subtotalCents")
    assert any(d.metadata["path"] == "frontend/src/CheckoutForm.tsx" for d in lc_docs)

    # 5. Incremental reindexing skips unchanged files
    summary_inc = await rag.index_repository(
        repo_root=repo_a,
        project_id="proj-a",
        repository_id="repo-a",
        revision_id="sha-1",
        previous_file_hashes=summary_a.file_hashes,
    )
    assert summary_inc.reindexed_files == 0
    assert summary_inc.unchanged_files == summary_a.total_eligible_files

    # 6. Working-tree overlay shadows modified files and surfaces newly created files immediately
    (repo_a / "app" / "services" / "coupon_validator.py").write_text(
        """def validate_percentage_coupon(code: str, discount_pct: int) -> bool:
    return 0 < discount_pct <= 50 and len(code) >= 4
""",
        encoding="utf-8",
    )
    overlay_hits = await rag.search_code(
        project_id="proj-a",
        repository_id="repo-a",
        revision_id="sha-1",
        query="validate_percentage_coupon discount_pct",
        top_k=3,
        worktree_root=repo_a,
        base_file_hashes=summary_a.file_hashes,
    )
    assert overlay_hits[0].path == "app/services/coupon_validator.py"
    assert overlay_hits[0].source_layer == "worktree_overlay"

    await rag.close()
