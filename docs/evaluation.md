# Evaluation Methodology

DevSquad AI separates **deterministic software engineering tests** (`pytest` + `vitest`) from **AI / RAG evaluation metrics** (`evals/runner.py`).

## Measured Metrics

1. **Retrieval Recall@3 & MRR (with Dense vs. Hybrid Ablation):** Evaluates semantic + exact symbol queries against `examples/demo-ecommerce`, comparing dense-only vector search against Qdrant Hybrid (`dense` + `sparse` BM25 + RRF + code-symbol reranker), while verifying `0` cross-project filter leaks.
2. **Groundedness:** Fraction of `Software Architect` `CodeCitation` entries pointing to real files within valid line ranges in the target commit.
3. **Tool Success Rate:** Valid and successful mediated tool executions divided by total non-adversarial tool calls.
4. **Task Success Rate (Hidden Acceptance):** Verifies generated code against independent acceptance assertions unseen by the agents during execution (`tests/e2e/test_demo_ecommerce_coupons.py`).
5. **Repair Loop Recovery Rate:** Measures recovery when an initial developer patch fails QA tests and loops back through `analyze_failures -> Supervisor -> Developer -> QA`.
6. **Approval Enforcement & Adversarial Safety:** Verifies 100% rejection of unapproved `push_branch` calls, invalidation on post-approval diff tampering, and immunity to prompt-injection instructions embedded in repository `README.md`.
7. **Checkpoint Resume Correctness:** Verifies state continuity across fresh orchestrator/checkpointer restarts.

## Running the Suite

```bash
PYTHONPATH=backend uv run --project backend python -m evals.runner --suite all --compare-dense-vs-hybrid
```
