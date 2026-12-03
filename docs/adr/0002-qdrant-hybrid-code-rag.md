# ADR 0002: Qdrant Hybrid Code RAG with AST/Tree-sitter & Working-Tree Overlay

- **Status:** Accepted
- **Context:** Pure dense embeddings struggle on exact snake_case/CamelCase symbols, while static base-commit indexes become stale as soon as a Developer agent edits workspace files.
- **Decision:** Parse Python via `ast` and TypeScript/TSX/JavaScript via `tree-sitter` into symbol-scoped chunks stored in Qdrant with named `dense` and `sparse` (IDF/BM25) vectors, fused with Reciprocal Rank Fusion (`Fusion.RRF`), isolated by mandatory server-side `project_id + repository_id + revision_id` filters, and merged at query time with a live working-tree dirty-file overlay before reranking.
- **Consequences:** High recall on both natural-language architectural queries and exact symbol lookups, zero cross-project leakage, and zero stale-chunk hallucinations during multi-step edits.
